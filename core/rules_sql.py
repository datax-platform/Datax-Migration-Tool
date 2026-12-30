"""Traduce las reglas de transform_report (pandas) a pasos SQL para el modelo DBT del producto.

Las reglas que genera la herramienta (perfilado, sugerencia de nombres y comparación con Analyze) tienen una
forma fija; cada una se reconoce y se escribe como una CTE de PostgreSQL. Así el mismo resultado sirve para un
producto Python (Product_Base) o DBT. Una regla que no se reconoce no se inventa: queda como comentario
'-- REVISAR' en el modelo para traducirla a mano.
"""
from __future__ import annotations

import ast
import re
from typing import Any, Dict, List, Optional, Tuple

_C = r"'(\w+)'"  # nombre de columna entre comillas

PATTERNS = [
    # Filas 'Total ...' (perfilado)
    ("contains_not", re.compile(
        rf"^dataframe = dataframe\[~dataframe\[{_C}\]\.astype\(str\)\.str\.contains\(r'(.+)', case=False, na=False\)\]$")),
    # Quedarse solo con algunos valores (ej. los parámetros que publica el producto)
    ("isin", re.compile(rf"^dataframe = dataframe\[dataframe\[{_C}\]\.isin\((\[.*\])\)\]$")),
    # Fila puntual a quitar (banner, '*')
    ("neq", re.compile(rf"^dataframe = dataframe\[dataframe\[{_C}\] != (.+)\]$")),
    # Código [123] -> columna orden_<dim>
    ("bracket_orden", re.compile(
        rf"^dataframe\[{_C}\] = pd\.to_numeric\(dataframe\[{_C}\]\.astype\(str\)\.str\.extract\(r'\^\\\[\(\\d\+\)\\\]'\)\[0\], "
        r"errors='coerce'\)\.astype\('Int64'\)$")),
    # Quitar el código [123] del texto
    ("bracket_strip", re.compile(
        rf"^dataframe\[{_C}\] = dataframe\[{_C}\]\.astype\(str\)\.str\.replace\(r'\^\\\[\\d\+\\\]\\s\*', '', regex=True\)$")),
    # Renombrar valores (T9)
    ("map", re.compile(rf"^dataframe\[{_C}\] = dataframe\[{_C}\]\.replace\((\{{.*\}})\)$")),
    # Marcador de vacío ('.')
    ("empty", re.compile(rf"^dataframe\[{_C}\] = dataframe\[{_C}\]\.fillna\((.+?)\)\.replace\('', (.+)\)$")),
    # Fecha de inicio
    ("start", re.compile(rf"^dataframe = dataframe\[pd\.to_datetime\(dataframe\[{_C}\]\) >= '(\d{{4}}-\d{{2}}-\d{{2}})'\]$")),
    # Años con solo diciembre
    ("annual", re.compile(
        rf"^dataframe = dataframe\[~\(pd\.to_datetime\(dataframe\[{_C}\]\)\.dt\.year\.isin\((\[.*\])\) "
        rf"& \(pd\.to_datetime\(dataframe\[{_C}\]\)\.dt\.month != 12\)\)\]$")),
    # Columna orden_<dim> con valores fijos (8, 9...)
    ("orden_map", re.compile(rf"^dataframe\[{_C}\] = dataframe\[{_C}\]\.map\((\{{.*\}})\)\.astype\('Int64'\)$")),
    # Pivot (T2): valores de dimensiones -> columnas de hecho
    ("pivot", re.compile(r"^_d = (\[.*?\]); _v = '(\w+)'; _p = (\{.*?\}); _k = .*unstack\('_col'\).*$")),
    # Grilla completa periodo x dimensiones
    ("grid", re.compile(r"^_f = (\[.*?\]); _k = .*how='cross'\)\.merge\(dataframe, on=_k \+ \['(\w+)'\], how='left'\)$")),
]


def lit(v: Any) -> str:
    """Literal SQL."""
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        return repr(v)
    return "'" + str(v).replace("'", "''") + "'"


def q(name: str) -> str:
    return name if re.match(r"^[a-z_][a-z0-9_]*$", name) else '"' + name.replace('"', '""') + '"'


def _pg_regex(py: str) -> str:
    # \b de Python = \y en PostgreSQL (en PG \b es retroceso)
    return py.replace(r"\b", r"\y")


def parse_rule(rule: str) -> Optional[Dict[str, Any]]:
    """Regla pandas -> paso SQL {'op': 'where'|'set'|'grid', ...}. None si no se reconoce."""
    r = (rule or "").strip()
    for kind, rx in PATTERNS:
        m = rx.match(r)
        if not m:
            continue
        g = m.groups()
        try:
            if kind == "contains_not":
                return {"op": "where", "sql": f"NOT (COALESCE({q(g[0])}::text, '') ~* {lit(_pg_regex(g[1]))})"}
            if kind == "isin":
                vals = ast.literal_eval(g[1])
                return {"op": "where", "sql": f"{q(g[0])} IN ({', '.join(lit(v) for v in vals)})"} if vals else None
            if kind == "neq":
                return {"op": "where", "sql": f"{q(g[0])} IS DISTINCT FROM {lit(ast.literal_eval(g[1]))}"}
            if kind == "bracket_orden":
                return {"op": "set", "col": g[0], "type": "integer",
                        "sql": f"(substring({q(g[1])}::text from '^\\[(\\d+)\\]'))::integer"}
            if kind == "bracket_strip" and g[0] == g[1]:
                return {"op": "set", "col": g[0], "sql": f"regexp_replace({q(g[1])}::text, '^\\[\\d+\\]\\s*', '')"}
            if kind == "map" and g[0] == g[1]:
                mapping = ast.literal_eval(g[2])
                whens = " ".join(f"WHEN {lit(a)} THEN {lit(b)}" for a, b in mapping.items())
                return {"op": "set", "col": g[0], "sql": f"CASE {q(g[1])} {whens} ELSE {q(g[1])} END"}
            if kind == "empty" and g[0] == g[1]:
                marker = ast.literal_eval(g[2])
                return {"op": "set", "col": g[0], "sql": f"COALESCE(NULLIF({q(g[1])}, ''), {lit(marker)})"}
            if kind == "start":
                return {"op": "where", "sql": f"{q(g[0])} >= DATE {lit(g[1])}"}
            if kind == "annual" and g[0] == g[2]:
                years = ", ".join(str(int(y)) for y in ast.literal_eval(g[1]))
                return {"op": "where",
                        "sql": f"NOT (EXTRACT(YEAR FROM {q(g[0])}) IN ({years}) AND EXTRACT(MONTH FROM {q(g[0])}) <> 12)"}
            if kind == "orden_map":
                mapping = ast.literal_eval(g[2])
                whens = " ".join(f"WHEN {lit(a)} THEN {int(b)}" for a, b in mapping.items())
                return {"op": "set", "col": g[0], "type": "integer", "sql": f"(CASE {q(g[1])} {whens} END)::integer"}
            if kind == "pivot":
                return {"op": "pivot", "dims": ast.literal_eval(g[0]), "fact": g[1], "map": ast.literal_eval(g[2])}
            if kind == "grid":
                return {"op": "grid", "facts": ast.literal_eval(g[0]), "time": g[1]}
        except (ValueError, SyntaxError):
            return None
    return None


def rate_date_sql(expr: str, frequency: str) -> str:
    """Fecha cuyo TC usa Analyze: el último día del periodo (igual que published_compare.period_rate_dates).
    expr es una expresión SQL de fecha (ej. p.tiempo)."""
    f = (frequency or "").lower().strip()
    c = expr
    if f == "mensual":
        return f"(date_trunc('month', {c}) + interval '1 month - 1 day')::date"
    if f == "trimestral":
        return f"(date_trunc('quarter', {c}) + interval '3 month - 1 day')::date"
    if f == "semestral":
        return (f"(CASE WHEN EXTRACT(MONTH FROM {c}) <= 6 THEN make_date(EXTRACT(YEAR FROM {c})::int, 6, 30) "
                f"ELSE make_date(EXTRACT(YEAR FROM {c})::int, 12, 31) END)")
    if f == "anual":
        return f"make_date(EXTRACT(YEAR FROM {c})::int, 12, 31)"
    return f"{c}::date"


# Tipo de cambio oficial del BCB en V2 (reporte 219): Bs por US$
FX_SOURCE = ("bcb", "DATA_D_BO_000000219_01")
FX_FILTER = "fx.nv4 = 'USD' AND fx.nv5 = 'Tipo de Cambio Oficial (TCO) (BS / USD)'"


AUX_SOURCE = "data_aux_prod"


def _norm_sql(expr: str) -> str:
    """Igual que _aux_norm del robot Python: sin acentos, espacios simples y en minúsculas."""
    return (f"lower(btrim(regexp_replace(regexp_replace(normalize({expr}, NFKD), '[\\u0300-\\u036f]', '', 'g'), "
            "'\\s+', ' ', 'g')))")


def enrich_ctes(prefix: str, prev: str, cols: List[str], cfg: Dict[str, Any], n: int) -> Tuple[List[str], str, List[str]]:
    """El cruce de enrich_from_aux en SQL: equivalencia manual, nombre exacto o nombre normalizado (si no es ambiguo).
    Sin dato queda '.', como en el robot Python."""
    key, columns = cfg["df_key"], cfg["columns"]
    src = {c: '"' + c.replace('"', '""') + '"' for c in [cfg["aux_key"]] + list(columns)}
    k = f"btrim({src[cfg['aux_key']]}::text)"
    aux, cat, mp, out = f"{prefix}_aux{n}_src", f"{prefix}_aux{n}", f"{prefix}_aux{n}_map", f"{prefix}_e{n}"
    ctes = [
        f"{aux} AS (\n    -- Tabla auxiliar: columnas que la migración no trae\n    SELECT DISTINCT ON ({k})\n        {k} AS aux_key,\n        "
        + ",\n        ".join(f"btrim({src[s]}::text) AS {q(d)}" for s, d in columns.items())
        + f"\n    FROM {{{{ source('{AUX_SOURCE}', '{cfg['table']}') }}}}\n    WHERE {k} <> ''\n    ORDER BY {k}\n)",
        f"{cat} AS (\n    SELECT a.*, count(*) OVER (PARTITION BY a.aux_norm) AS aux_same\n"
        f"    FROM (SELECT *, {_norm_sql('aux_key')} AS aux_norm FROM {aux}) a\n)",
    ]
    aliases = cfg.get("aliases") or {}
    alias = "NULL"
    if aliases:
        alias = "CASE btrim(k.key) " + " ".join(f"WHEN {lit(a)} THEN {lit(b)}" for a, b in aliases.items()) + " END"
    ctes.append(
        f"{mp} AS (\n    SELECT DISTINCT ON (k.key) k.key, a.*\n"
        f"    FROM (SELECT DISTINCT {q(key)}::text AS key FROM {prev}) k\n"
        f"    JOIN {cat} a\n      ON a.aux_key = {alias}\n      OR a.aux_key = btrim(k.key)\n"
        f"      OR (a.aux_same = 1 AND a.aux_norm = {_norm_sql('k.key')})\n"
        f"    ORDER BY k.key, (a.aux_key = {alias}) DESC NULLS LAST, (a.aux_key = btrim(k.key)) DESC\n)")
    items = [(f"COALESCE(m.aux_key, p.{q(c)}) AS {q(c)}" if c == key and cfg.get("use_aux_name", True) else f"p.{q(c)}")
             for c in cols if c not in columns.values()]
    for s, d in columns.items():
        empty = (cfg.get("empty_values") or {}).get(s, cfg.get("empty_value"))
        mark = f"CASE WHEN m.key IS NOT NULL THEN {lit(empty)} END, " if empty else ""
        items.append(f"COALESCE(NULLIF(m.{q(d)}, ''), {mark}'.') AS {q(d)}")
    ctes.append(f"{out} AS (\n    SELECT\n        " + ",\n        ".join(items)
                + f"\n    FROM {prev} p\n    LEFT JOIN {mp} m ON m.key = p.{q(key)}::text\n)")
    return ctes, out, [c for c in cols if c not in columns.values()] + list(columns.values())


def build_steps(prefix: str, base_cte: str, cols: List[str], facts: List[str], rules: List[str],
                currency: Optional[Dict[str, str]] = None, frequency: str = "",
                enrichments: Optional[List[Dict[str, Any]]] = None, post_rules: Optional[List[str]] = None) -> Dict[str, Any]:
    """Encadena las reglas (en el mismo orden que Product_Base: limpieza y luego filtros) como CTEs.
    Con tablas auxiliares: rules, luego el cruce y después post_rules (las que usan columnas del catálogo).

    Devuelve {ctes, last, cols, new_dims, new_facts, untranslated}."""
    ctes: List[str] = []
    cols = list(cols)
    facts = list(facts)
    new_dims: List[str] = []
    new_facts: List[str] = []
    untranslated: List[str] = []
    removed_cols: set = set()
    prev = base_cte
    i = 0

    def emit(sql: str) -> None:
        nonlocal prev, i
        i += 1
        name = f"{prefix}_s{i}"
        ctes.append(f"{name} AS (\n{sql}\n)")
        prev = name

    pending = list(rules or []) + ([None] if enrichments else []) + list(post_rules or [])
    for rule in pending:
        if rule is None:  # punto del cruce con las tablas auxiliares
            for n, cfg in enumerate(enrichments, 1):
                new, prev, cols = enrich_ctes(prefix, prev, cols, cfg, n)
                ctes.extend(new)
                new_dims.extend(d for d in cfg["columns"].values() if d not in new_dims)
            continue
        step = parse_rule(rule)
        if step is None:
            untranslated.append(rule)
            continue
        if step["op"] == "where":
            emit(f"    SELECT * FROM {prev}\n    WHERE {step['sql']}")
        elif step["op"] == "set":
            col = step["col"]
            if col in cols:
                items = [f"{step['sql']} AS {q(c)}" if c == col else q(c) for c in cols]
            else:
                items = [q(c) for c in cols] + [f"{step['sql']} AS {q(col)}"]
                cols.append(col)
                new_dims.append(col)
            emit("    SELECT\n        " + ",\n        ".join(items) + f"\n    FROM {prev}")
        elif step["op"] == "pivot":
            dims, fact = step["dims"], step["fact"]
            keys = [c for c in cols if c not in dims and c != fact]
            outs = []
            for combo, out in step["map"].items():
                vals = combo.split("|")
                cond = " AND ".join(f"{q(d)} = {lit(v)}" for d, v in zip(dims, vals))
                outs.append(f"MAX({q(fact)}) FILTER (WHERE {cond}) AS {q(out)}")
            emit("    -- Pivot (T2): un hecho por fila -> una columna por cada valor de " + ", ".join(dims) + "\n"
                 "    -- (si hay varias filas por clave se toma MAX: sin columna de hora no hay 'última' en SQL)\n"
                 "    SELECT\n        " + ",\n        ".join([q(k) for k in keys] + outs)
                 + f"\n    FROM {prev}\n    GROUP BY {', '.join(q(k) for k in keys)}")
            removed = set(dims) | {fact}
            cols = keys + [o for o in step["map"].values()]
            facts = [f for f in facts if f not in removed] + list(step["map"].values())
            new_facts.extend(o for o in step["map"].values() if o not in new_facts)
            removed_cols.update(removed)
        elif step["op"] == "grid":
            t = step["time"]
            gfacts = [f for f in step["facts"] if f in cols]
            keys = [c for c in cols if c not in gfacts and c != t]
            on = " AND ".join([f"d.{q(k)} IS NOT DISTINCT FROM k.{q(k)}" for k in keys] + [f"d.{q(t)} = p.{q(t)}"])
            sel = [f"k.{q(c)}" if c in keys else (f"p.{q(c)}" if c == t else f"d.{q(c)}") for c in cols]
            emit("    -- Grilla completa como Analyze: todas las combinaciones periodo x dimensiones\n"
                 "    SELECT\n        " + ",\n        ".join(sel)
                 + f"\n    FROM (SELECT DISTINCT {', '.join(q(k) for k in keys)} FROM {prev}) k"
                 + f"\n    CROSS JOIN (SELECT DISTINCT {q(t)} FROM {prev}) p"
                 + f"\n    LEFT JOIN {prev} d ON {on}")

    if currency and currency.get("amount_col") and currency.get("converted_col"):
        amount, conv = currency["amount_col"], currency["converted_col"]
        date_col = currency.get("date_col") or "tiempo"
        op = "/" if (currency.get("from", "BOB").upper(), currency.get("to", "USD").upper()) == ("BOB", "USD") else "*"
        emit("    -- Tipo de cambio de compra del BCB del último día del periodo (último dato publicado a esa fecha)\n"
             f"    SELECT p.*, p.{q(amount)} {op} fx.valor AS {q(conv)}\n"
             f"    FROM {prev} p\n"
             "    LEFT JOIN LATERAL (\n"
             f"        SELECT fx.valor FROM {{{{ source('{FX_SOURCE[0]}', '{FX_SOURCE[1]}') }}}} fx\n"
             f"        WHERE {FX_FILTER} AND fx.fecha <= {rate_date_sql('p.' + q(date_col), frequency)}\n"
             "        ORDER BY fx.fecha DESC LIMIT 1\n"
             "    ) fx ON TRUE")
        if conv not in cols:
            cols.append(conv)
            new_facts.append(conv)

    return {"ctes": ctes, "last": prev, "cols": cols, "new_dims": new_dims, "new_facts": new_facts,
            "removed": sorted(removed_cols), "untranslated": untranslated}
