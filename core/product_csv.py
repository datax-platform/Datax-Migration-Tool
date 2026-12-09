"""csv_sql de productos: generador, validador y vista previa (SOLO LECTURA).

El nodo post_load de los DAGs de producto lee `data_base.csv_sql` y llama a
Product_Base.create_csv / create_free_csv, que no ejecutan la consulta tal cual:
le pegan texto al final (ORDER BY tiempo / WHERE tiempo <= free_date). Este módulo
reproduce esas mismas operaciones de texto para que se vea exactamente qué SQL
correrá Airflow, valida las reglas que hacen fallar esa concatenación y permite
previsualizar el resultado.

Nada de aquí escribe en ninguna base de datos ni sube archivos: el INSERT de
registro se devuelve como texto para revisarlo y ejecutarlo a mano.
"""

import re
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from sqlalchemy import text

TECHNICAL_COLUMNS = ("id", "robot", "fecha_creacion", "fecha_modificacion", "observations")
NUMERIC_TYPES = ("numeric", "float", "double", "int", "decimal", "real", "bigint", "smallint")
DATE_TYPES = ("date", "timestamp")

# product_tools.get_free_date: períodos más recientes que quedan fuera del CSV gratuito
FREE_PERIODS = {"diario": 60, "semanal": 12, "mensual": 6, "trimestral": 5, "semestral": 4, "anual": 2}

ACRONYMS = {"bs": "Bs", "us": "USD", "usd": "USD", "ufv": "UFV", "mn": "MN", "me": "ME", "eur": "EUR",
            "pib": "PIB", "ipc": "IPC", "tre": "TRE", "id": "ID"}

# Mismo patrón que usa sqlalchemy.text() para detectar parámetros ":nombre"
BIND_PARAM_RE = re.compile(r"(?<![:\w\\]):(\w+)(?!:)")
WRITE_KEYWORDS_RE = re.compile(
    r"\b(insert|update|delete|merge|drop|alter|create|truncate|grant|revoke|copy|call|do|vacuum|comment)\b",
    re.IGNORECASE,
)


def _is_numeric(ctype: str) -> bool:
    return any(t in (ctype or "").lower() for t in NUMERIC_TYPES)


def _ident(name: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_]", "_", (name or "").strip().lower())
    return re.sub(r"_+", "_", clean).strip("_")


def presentation_name(column: str) -> str:
    """'monto_bs' -> 'Monto Bs', 'orden_cuenta' -> 'Orden Cuenta', 'tipo_entidad' -> 'Tipo Entidad'."""
    words = [w for w in _ident(column).split("_") if w]
    return " ".join(ACRONYMS.get(w, w.capitalize()) for w in words) or column


def _time_parts(frequency: str) -> List[Tuple[str, str]]:
    """Columnas jerárquicas de tiempo según la frecuencia del producto."""
    freq = (frequency or "").lower().strip()
    year = ("Año", 'EXTRACT(YEAR FROM tiempo::date)::int')
    month = ("Mes", 'EXTRACT(MONTH FROM tiempo::date)::int')
    day = ("Día", 'EXTRACT(DAY FROM tiempo::date)::int')
    if freq == "anual":
        return [year]
    if freq == "semestral":
        return [year, ("Semestre", "CASE WHEN EXTRACT(MONTH FROM tiempo::date) <= 6 THEN 1 ELSE 2 END")]
    if freq == "trimestral":
        return [year, ("Trimestre", 'EXTRACT(QUARTER FROM tiempo::date)::int')]
    if freq == "mensual":
        return [year, month]
    return [year, month, day]


MONTH_NAMES_ES = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto",
                  "Septiembre", "Octubre", "Noviembre", "Diciembre"]


def _sql_str(v: Any) -> str:
    return "'" + str(v).replace("'", "''") + "'"


def _month_name_expr() -> str:
    whens = " ".join(f"WHEN {i} THEN {_sql_str(m)}" for i, m in enumerate(MONTH_NAMES_ES, start=1))
    return f"CASE EXTRACT(MONTH FROM tiempo::date)::int {whens} END"


# Formato estándar del CSV que recibe el cliente (visto en el export de Analyze de SPIM_1053_BMXD):
# Año; Mes con nombre; 'orden <dim>' antes de su dimensión; '.' cuando un nivel no tiene valor; sin Tiempo.
# Se aplica por defecto cuando no hay CSV del cliente con qué comparar. Confirmar con más exports de clientes.
# Día con dos dígitos ('01'), como lo muestra Analyze (ej. S_BODBB_11_000825).
DEFAULT_CSV_FORMAT: Dict[str, Any] = {"month_names": True, "include_tiempo": False, "empty_marker": ".", "day_padded": True}


def generate_csv_sql(
    product_code: str,
    business_columns: List[Dict[str, Any]],
    aliases: Optional[Dict[str, str]] = None,
    frequency: str = "",
    include_time_parts: bool = True,
    options: Optional[Dict[str, Any]] = None,
) -> str:
    """Propone el csv_sql del producto a partir de sus columnas de negocio.

    Respeta lo que create_csv/create_free_csv necesitan: un único SELECT, sin WHERE,
    ORDER BY, GROUP BY ni LIMIT, y la columna `tiempo` de la tabla sin ambigüedad.

    options (formato del CSV que recibe el cliente):
      month_names: Mes como nombre en español ('Enero') en vez de número.
      include_tiempo: publicar o no la columna Tiempo (create_csv ordena por tiempo igual).
      orden: {columna_dimension: {"header": "orden Destino Nv1", "values": {valor: numero}}}
             -> columna de orden calculada con CASE, justo antes de su dimensión.
      column_order: lista de encabezados en el orden del cliente.
      empty_marker: texto para una dimensión sin valor ('.'); '' o None = dejar vacío.
      hidden: columnas del producto que se guardan en la tabla pero NO salen en el CSV
              (ej. nv1 = 'Destino' constante: en Analyze es el nombre de la jerarquía).
    Las claves que falten toman DEFAULT_CSV_FORMAT.
    """
    opts = {**DEFAULT_CSV_FORMAT, **(options or {})}
    sql = _generate_csv_sql(product_code, business_columns, aliases, frequency, include_time_parts, opts)
    return sql


def _generate_csv_sql(product_code, business_columns, aliases, frequency, include_time_parts, opts) -> str:
    month_names = bool(opts.get("month_names"))
    include_tiempo = opts.get("include_tiempo", True) is not False
    empty = opts.get("empty_marker")
    hidden = {_ident(h) for h in (opts.get("hidden") or [])}
    orden_opts = {(_ident(k)): v for k, v in (opts.get("orden") or {}).items() if v and v.get("values")}
    aliases = {(_ident(k)): v for k, v in (aliases or {}).items() if v}
    cols = []
    seen = set()
    for col in business_columns or []:
        name = _ident(col.get("name", ""))
        if not name or name in TECHNICAL_COLUMNS or name in seen:
            continue
        seen.add(name)
        if name in hidden:
            continue
        cols.append({"name": name, "type": (col.get("type") or "text").lower()})

    items: List[Tuple[str, str]] = []   # (encabezado, expresión)
    has_tiempo = any(c["name"] == "tiempo" for c in cols)
    if include_time_parts and has_tiempo:
        for alias, expr in _time_parts(frequency):
            if alias == "Mes" and month_names:
                expr = _month_name_expr()
            if alias == "Día" and opts.get("day_padded"):
                expr = "to_char(tiempo::date, 'DD')"
            items.append((alias, expr))

    dims = [c for c in cols if not _is_numeric(c["type"]) and c["name"] != "tiempo"]
    orders = {c["name"]: c for c in cols if c["name"].startswith("orden_")}
    facts = [c for c in cols if _is_numeric(c["type"]) and not c["name"].startswith("orden_")]

    def _alias(name):
        return aliases.get(name, presentation_name(name))

    if has_tiempo and (include_tiempo or not (include_time_parts and _time_parts(frequency))):
        items.append((aliases.get("tiempo", "Tiempo"), "tiempo"))
    for d in dims:
        oo = orden_opts.get(d["name"])
        if oo:  # orden calculado (ej. 'orden Destino Nv1'), antes de su dimensión como lo recibe el cliente
            whens = " ".join(f"WHEN {_sql_str(v)} THEN {int(n)}" for v, n in oo["values"].items())
            items.append((oo.get("header") or f"orden {_alias(d['name'])}", f"CASE {d['name']} {whens} END"))
        order_col = orders.pop(f"orden_{d['name']}", None)
        if order_col and not oo:  # columna de orden del producto: antes de su dimensión, como la recibe el cliente
            items.append((aliases.get(order_col["name"]) or f"orden {_alias(d['name'])}", order_col["name"]))
        expr = f"COALESCE(NULLIF({d['name']}, ''), {_sql_str(empty)})" if empty else d["name"]
        items.append((_alias(d["name"]), expr))
    for o in orders.values():
        items.append((_alias(o["name"]), o["name"]))
    for f in facts:
        items.append((_alias(f["name"]), f["name"]))

    order = [str(h).strip().lower() for h in (opts.get("column_order") or [])]
    if order:
        pos = {h: i for i, h in enumerate(order)}
        items = sorted(items, key=lambda it: pos.get(it[0].strip().lower(), len(pos)))

    lines = [f'{expr} AS "{alias}"' for alias, expr in items] or ["*"]
    return "SELECT\n    " + ",\n    ".join(lines) + f'\nFROM database."{product_code}"'


# ---------------------------------------------------------------------------
# Reproducción exacta de Product_Base.create_csv / create_free_csv
# ---------------------------------------------------------------------------

def build_plus_sql(csv_sql: str) -> str:
    """Igual que Product_Base.create_csv(plus=True)."""
    sql = (csv_sql or "").strip()
    if not sql:
        return ""
    sql = sql[:-1].strip() if sql[-1] == ";" else sql
    sql = sql + " ORDER BY tiempo ASC;" if "ORDER" not in sql else sql
    return sql


def build_free_sql(csv_sql: str, free_date: str) -> str:
    """Igual que Product_Base.create_free_csv seguido de create_csv(plus=False)."""
    sql = (csv_sql or "").strip()
    if not sql:
        return ""
    sql = sql[:-1].strip() if sql[-1] == ";" else sql
    sql = sql + f" AND tiempo <= '{free_date}';" if "WHERE" in sql.upper() else sql + f" WHERE tiempo <= '{free_date}'"
    sql = sql + " ORDER BY tiempo ASC;"
    return build_plus_sql(sql)  # create_free_csv delega en create_csv


def _strip_literals(sql: str) -> str:
    return re.sub(r"'(?:[^']|'')*'", "''", sql or "")


def validate_csv_sql(
    csv_sql: str,
    product_code: str = "",
    business_columns: Optional[List[Dict[str, Any]]] = None,
    data_frequency: str = "",
) -> Dict[str, Any]:
    """Valida el csv_sql contra lo que realmente hará el post_load de Airflow."""
    issues: List[Dict[str, str]] = []

    def add(level: str, rule: str, message: str):
        issues.append({"level": level, "rule": rule, "message": message})

    sql = (csv_sql or "").strip()
    if not sql:
        add("error", "vacio", "csv_sql está vacío: create_csv falla con IndexError (sql[-1]).")
        return {"ok": False, "issues": issues}

    body = sql[:-1].strip() if sql.endswith(";") else sql
    no_lit = _strip_literals(body)
    no_lit_nocomments = re.sub(r"--[^\n]*", "", re.sub(r"/\*.*?\*/", "", no_lit, flags=re.S))
    upper = no_lit_nocomments.upper()

    if not re.match(r"^\s*(WITH|SELECT)\b", no_lit_nocomments, re.IGNORECASE):
        add("error", "select", "Debe ser una consulta SELECT (o WITH ... SELECT).")
    if ";" in no_lit_nocomments:
        add("error", "una_sentencia", "Contiene más de una sentencia (';' en medio). Solo se permite un SELECT.")
    if WRITE_KEYWORDS_RE.search(no_lit_nocomments):
        add("error", "solo_lectura", f"Contiene una palabra de escritura/DDL: {WRITE_KEYWORDS_RE.search(no_lit_nocomments).group(0).upper()}.")

    # Reglas que rompen la concatenación de texto de Product_Base (comparación textual, igual que el código)
    if "WHERE" in body.upper():
        add("error", "where",
            "Tiene WHERE (o la palabra 'where' en algún nombre): create_free_csv agrega "
            "\" AND tiempo <= '...';\" con punto y coma y luego \" ORDER BY tiempo ASC;\", "
            "generando dos sentencias -> el CSV free falla. Filtra en transform_report o en el modelo DBT.")
    if "ORDER" in body:
        add("error", "order",
            "Contiene 'ORDER': create_csv ya no agrega ORDER BY tiempo al plus y create_free_csv agrega "
            "un segundo ORDER BY -> el CSV free falla. Quita el ORDER BY (se ordena solo por tiempo).")
    for kw, why in (("GROUP BY", "el WHERE del free quedaría después del GROUP BY"),
                    ("HAVING", "el WHERE del free quedaría después del HAVING"),
                    ("LIMIT", "el WHERE/ORDER BY quedarían después del LIMIT"),
                    ("OFFSET", "el WHERE/ORDER BY quedarían después del OFFSET"),
                    ("UNION", "el WHERE del free solo filtraría la última parte del UNION"),
                    ("FETCH ", "el WHERE/ORDER BY quedarían después del FETCH")):
        if re.search(r"\b" + kw.strip().replace(" ", r"\s+") + r"\b", upper):
            add("error", kw.strip().lower().replace(" ", "_"), f"Contiene {kw.strip()}: {why}. Hazlo en el modelo/transform.")
    last_line = body.splitlines()[-1] if body.splitlines() else ""
    if "--" in _strip_literals(last_line):
        add("error", "comentario_final",
            "La última línea tiene un comentario '--': el ' ORDER BY tiempo ASC' que se agrega al final quedaría comentado.")

    if not re.search(r"\btiempo\b", no_lit_nocomments, re.IGNORECASE) and not re.search(r"\bSELECT\s+\*", upper):
        add("error", "tiempo", "No usa la columna tiempo: ORDER BY tiempo y WHERE tiempo <= free_date fallarían.")
    if re.search(r"\bJOIN\b", upper) and re.search(r"(?<![\.\w])tiempo\b", no_lit_nocomments):
        add("warning", "tiempo_ambiguo",
            "Hay JOIN: el 'WHERE tiempo' y 'ORDER BY tiempo' se agregan sin alias de tabla; si dos tablas "
            "tienen columna tiempo, PostgreSQL dará 'column reference \"tiempo\" is ambiguous'.")
    # ORDER BY tiempo (sin comillas = "tiempo") toma primero un alias de salida exactamente "tiempo"
    alias_tiempo = r'\b[Aa][Ss]\s+(?:"tiempo"|(?i:tiempo)(?![\w"]))'
    if re.search(alias_tiempo, no_lit_nocomments) and not re.search(
            r'(?:^|[\s,(])(?i:tiempo)\s+' + alias_tiempo[2:], no_lit_nocomments):
        add("warning", "alias_tiempo", "Otra expresión usa el alias 'tiempo': ORDER BY tiempo ordenaría por ella, no por la fecha.")

    binds = sorted(set(BIND_PARAM_RE.findall(re.sub(r"::\w+", "", body))))
    if binds:
        add("error", "parametros",
            f"sqlalchemy.text() interpretará {', '.join(':' + b for b in binds)} como parámetros (incluso dentro de "
            "comillas, ej. 'valor :x') y fallará por falta de valor. Quita el ':' o escápalo con '\\:'.")

    if re.search(r"\bSELECT\s+\*", upper) or re.search(r",\s*\*\s*(,|FROM)", upper):
        add("warning", "select_asterisco", "SELECT * expone columnas técnicas (id, robot, fechas de auditoría) en el CSV.")
    no_aliases = re.sub(r'"[^"]*"', '""', no_lit_nocomments)
    exposed_tech = [c for c in TECHNICAL_COLUMNS if re.search(r"(?<![\w.])" + c + r"(?!\w)", no_aliases, re.IGNORECASE)]
    if exposed_tech:
        add("warning", "columnas_tecnicas", f"Proyecta columnas técnicas que el cliente no debe ver: {', '.join(exposed_tech)}.")

    m = re.search(r'\bFROM\s+("?)(\w+)\1\s*\.\s*("?)([\w]+)\3', no_lit_nocomments, re.IGNORECASE)
    if not m:
        add("warning", "tabla", 'No se encontró FROM database."<codigo_producto>".')
    else:
        schema, quoted, table = m.group(2), m.group(3), m.group(4)
        if schema.lower() != "database":
            add("warning", "esquema", f"El esquema es '{schema}'; las tablas de producto viven en el esquema 'database'.")
        if not quoted and table != table.lower():
            add("error", "comillas", f'La tabla {table} va sin comillas: PostgreSQL la buscará como {table.lower()}. Usa database."{table}".')
        if product_code and table != product_code:
            add("warning", "codigo", f"La tabla es {table} pero el producto es {product_code}.")

    aliases = re.findall(r'\bAS\s+"([^"]+)"', body, re.IGNORECASE) + re.findall(r"\bAS\s+([A-Za-z_]\w*)", no_lit_nocomments)
    dup = sorted({a for a in aliases if aliases.count(a) > 1})
    if dup:
        add("error", "alias_duplicado", f"Alias repetidos en el CSV: {', '.join(dup)}.")

    if business_columns:
        tcol = next((c for c in business_columns if _ident(c.get("name", "")) == "tiempo"), None)
        if tcol and not any(t in (tcol.get("type") or "").lower() for t in DATE_TYPES):
            add("error", "tipo_tiempo",
                f"La columna tiempo es '{tcol.get('type')}': get_free_date hace strftime sobre ella, debe ser date/timestamp.")
        missing = [
            _ident(c.get("name", "")) for c in business_columns
            if _ident(c.get("name", "")) not in TECHNICAL_COLUMNS
            and not re.search(r"\b" + re.escape(_ident(c.get("name", ""))) + r"\b", no_lit_nocomments)
        ]
        if missing:
            add("info", "columnas_omitidas", f"Columnas del producto que no salen en el CSV: {', '.join(missing)}.")
        if not re.search(r"\bEXTRACT\s*\(|date_part|to_char|\bdim_tiempo\b", no_lit_nocomments, re.IGNORECASE):
            add("info", "jerarquia_tiempo", "No descompone tiempo (Año/Mes/Día): Analyze no tendrá la jerarquía temporal.")

    if data_frequency:
        if data_frequency.lower().strip() not in FREE_PERIODS:
            add("error", "frecuencia",
                f"data_frequency '{data_frequency}' no es válida para get_free_date ({', '.join(FREE_PERIODS)}): "
                "el post_load lanza ValueError.")

    return {"ok": not any(i["level"] == "error" for i in issues), "issues": issues}


# ---------------------------------------------------------------------------
# Registro en platform_db (solo texto)
# ---------------------------------------------------------------------------

def _q(value: Any) -> str:
    if value is None or value == "":
        return "NULL"
    return "'" + str(value).replace("'", "''") + "'"


def generate_registration_sql(
    product_code: str,
    name: str,
    data_frequency: str,
    csv_sql: str,
    reports: List[str],
    extra: Optional[Dict[str, Any]] = None,
) -> str:
    """INSERT de data_base + data_base_report según el manual de creación. NO se ejecuta."""
    extra = extra or {}
    fields = {
        "name": name or product_code,
        "db_code": product_code,
        "data_frequency": data_frequency,
        "update_frequenc": extra.get("update_frequenc") or data_frequency,
        "data_since": extra.get("data_since"),
        "updated_to": extra.get("updated_to"),
        "source": extra.get("source"),
        "acronym": extra.get("acronym"),
        "source_language": extra.get("source_language"),
        "observations": extra.get("observations"),
        "csv_sql": (csv_sql or "").strip().rstrip(";"),
        "description": extra.get("description"),
    }
    cols = ", ".join(fields)
    vals = ",\n    ".join(_q(v) for v in fields.values())
    rep_values = ",\n    ".join(f"({_q(product_code)}, {_q(r)})" for r in reports or []) or f"({_q(product_code)}, 'D_XX_000000000_01')"
    return (
        "-- VISTA PREVIA: este SQL NO se ejecuta desde la herramienta. Revísalo y córrelo a mano en platform_db.\n"
        "-- Campos omitidos a propósito (manual de creación): id_data_base, free_updated_to,\n"
        "-- next_update_date, creation_date, update_date.\n"
        f"INSERT INTO data_base ({cols})\nVALUES (\n    {vals}\n);\n\n"
        "-- Un registro por cada reporte que alimenta el producto\n"
        f"INSERT INTO data_base_report (db_code, report_code)\nVALUES\n    {rep_values};\n"
    )


# ---------------------------------------------------------------------------
# Vista previa
# ---------------------------------------------------------------------------

def compute_free_date(dates: pd.Series, data_frequency: str) -> Optional[str]:
    """Igual que product_tools.get_free_date, sobre una serie de fechas."""
    periods = FREE_PERIODS.get((data_frequency or "").lower().strip())
    if not periods:
        return None
    distinct = sorted({d for d in pd.to_datetime(dates, errors="coerce").dropna().dt.date}, reverse=True)[: periods + 1]
    return distinct[-1].strftime("%Y-%m-%d") if distinct else None


def _to_sqlite(sql: str) -> str:
    """Traducción mínima PostgreSQL -> SQLite para la simulación local."""
    s = sql
    s = re.sub(r'(?<![\w.])"?database"?\s*\.\s*', "", s, flags=re.IGNORECASE)
    parts = {"YEAR": "%Y", "MONTH": "%m", "DAY": "%d"}
    s = re.sub(
        r"EXTRACT\s*\(\s*(YEAR|MONTH|DAY)\s+FROM\s+([^)]+?)\)",
        lambda m: f"CAST(strftime('{parts[m.group(1).upper()]}', {m.group(2)}) AS INTEGER)",
        s, flags=re.IGNORECASE,
    )
    s = re.sub(
        r"EXTRACT\s*\(\s*QUARTER\s+FROM\s+([^)]+?)\)",
        lambda m: f"((CAST(strftime('%m', {m.group(1)}) AS INTEGER) + 2) / 3)",
        s, flags=re.IGNORECASE,
    )
    s = re.sub(r"to_char\(\s*([^,]+?)\s*,\s*'DD'\s*\)", lambda m: f"strftime('%d', {m.group(1)})", s, flags=re.IGNORECASE)
    s = re.sub(r"::\s*(date|int|integer|text|numeric|bigint|float|double precision|varchar)\b", "", s, flags=re.IGNORECASE)
    return s


def _records(df: pd.DataFrame, limit: int) -> List[Dict[str, Any]]:
    out = []
    for rec in df.head(limit).to_dict(orient="records"):
        out.append({k: (None if (v is None or (not isinstance(v, str) and pd.isna(v))) else (v if isinstance(v, (int, float, str, bool)) else str(v))) for k, v in rec.items()})
    return out


def simulate_locally(
    product_code: str,
    product_df: pd.DataFrame,
    csv_sql: str,
    data_frequency: str,
    limit: int = 50,
) -> Dict[str, Any]:
    """Corre plus/free sobre una tabla SQLite en memoria con la muestra transformada del producto."""
    result: Dict[str, Any] = {"mode": "local", "plus": None, "free": None, "free_date": None}
    df = product_df.copy()
    if "tiempo" in df.columns:
        df["tiempo"] = pd.to_datetime(df["tiempo"], errors="coerce").dt.strftime("%Y-%m-%d")
    free_date = compute_free_date(df["tiempo"], data_frequency) if "tiempo" in df.columns else None
    result["free_date"] = free_date
    with sqlite3.connect(":memory:") as conn:
        df.to_sql(product_code, conn, index=False)
        for key, sql in (("plus", build_plus_sql(csv_sql)),
                         ("free", build_free_sql(csv_sql, free_date or "1900-01-01"))):
            try:
                cur = conn.execute(_to_sqlite(sql).rstrip().rstrip(";"))
                cols = [d[0] for d in cur.description]
                rows = cur.fetchall()
                out = pd.DataFrame(rows, columns=cols)
                result[key] = {"ok": True, "columns": cols, "total_rows": len(out), "rows": _records(out, limit)}
            except Exception as exc:
                result[key] = {"ok": False, "error": str(exc), "sql_ejecutado": _to_sqlite(sql)}
    if free_date is None:
        result["free_note"] = (
            "Sin frecuencia válida: no se puede calcular free_date como get_free_date; se usó 1900-01-01 solo para probar la sintaxis."
        )
    return result


def preview_on_database(
    data_engine,
    product_code: str,
    csv_sql: str,
    data_frequency: str,
    limit: int = 50,
) -> Optional[Dict[str, Any]]:
    """Si la tabla database."<producto>" existe en DATA_DB_<PAIS>, ejecuta plus/free con LIMIT en una
    transacción READ ONLY que siempre se revierte. Devuelve None si no hay conexión o tabla."""
    if data_engine is None:
        return None
    if WRITE_KEYWORDS_RE.search(re.sub(r"'(?:[^']|'')*'", "''", csv_sql or "")):
        return {"mode": "database", "error": "Bloqueado: el csv_sql contiene palabras de escritura/DDL."}
    try:
        with data_engine.connect() as conn:
            trans = conn.begin()
            try:
                conn.execute(text("SET TRANSACTION READ ONLY"))
                exists = conn.execute(
                    text("SELECT 1 FROM information_schema.tables WHERE table_schema = 'database' AND table_name = :t"),
                    {"t": product_code},
                ).fetchone()
                if not exists:
                    return None
                periods = FREE_PERIODS.get((data_frequency or "").lower().strip())
                free_date = None
                if periods:
                    dates = conn.execute(
                        text(f'SELECT DISTINCT(tiempo) AS dates FROM "database"."{product_code}" ORDER BY dates DESC LIMIT {periods + 1}')
                    ).fetchall()
                    if dates and dates[-1][0] is not None:
                        free_date = dates[-1][0].strftime("%Y-%m-%d")
                result: Dict[str, Any] = {"mode": "database", "free_date": free_date}
                for key, sql in (("plus", build_plus_sql(csv_sql)),
                                 ("free", build_free_sql(csv_sql, free_date or "1900-01-01"))):
                    nested = conn.begin_nested()
                    try:
                        limited = sql.rstrip().rstrip(";") + f" LIMIT {int(limit)}"
                        res = conn.execute(text(limited))
                        cols = list(res.keys())
                        out = pd.DataFrame(res.fetchall(), columns=cols)
                        result[key] = {"ok": True, "columns": cols, "total_rows": None, "rows": _records(out, limit)}
                        nested.commit()
                    except Exception as exc:
                        nested.rollback()
                        result[key] = {"ok": False, "error": str(getattr(exc, "orig", exc)).strip()}
                return result
            finally:
                trans.rollback()
    except Exception:
        return None
