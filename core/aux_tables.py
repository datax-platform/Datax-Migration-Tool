"""Tablas auxiliares de PRUEBA para enriquecer el producto (ej. catálogo de estaciones).

La migración es la materia prima y NO se modifica. Una tabla auxiliar aporta columnas que la migración no trae
(Departamento, Provincia, Municipio, Propietario...) y se cruza con el producto por una clave (ej. la estación).

Dónde viven:
- en DATA_DB_<PAÍS>, esquema data_aux_prod (creado para esto), ej. data_aux_prod."SENAMHI_AUX". Solo se escribe
  dentro de ese esquema (la tabla importada y su registro '_aux_meta'); nunca en otros esquemas ni en la migración;
- sin conexión a la base, en una SQLite local de respaldo: output/aux_tables/aux.sqlite (ignorada por git).
Cada tabla guarda todas sus columnas como texto.

Cruce (enrichment), configuración:
    {"table": "SENAMHI_AUX",             # tabla auxiliar
     "df_key": "estacion",               # columna del producto (ya renombrada) con la que se cruza
     "aux_key": "station",               # columna de la tabla auxiliar
     "columns": {"owner": "propietario"},# columnas auxiliares que se agregan -> nombre en el producto
     "use_aux_name": true,               # publicar el nombre tal como está en la tabla auxiliar
     "empty_value": "n.d.",              # valor si la tabla auxiliar lo tiene vacío (solo filas que cruzan)
     "aliases": {"Corralmayu_m (Gprs)": "Corralmayu_M (GPRS)"}}  # equivalencias manuales
El cruce prueba, en orden: equivalencia manual, nombre exacto, nombre normalizado (sin mayúsculas, acentos ni
espacios de más). Lo que no cruza queda vacío y se informa.
"""
from __future__ import annotations

import io
import json
import os
import re
import unicodedata
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

AUX_SCHEMA = "data_aux_prod"          # esquema de DATA_DB_<PAÍS> para tablas auxiliares
META_TABLE = "_aux_meta"
AUX_DIR = os.path.join("output", "aux_tables")
AUX_DB = os.path.join(AUX_DIR, "aux.sqlite")
_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,62}$")


def _qi(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def table_name(raw: str) -> str:
    """Nombre de la tabla dentro de data_aux_prod, respetando mayúsculas (ej. 'SENAMHI AUX' -> SENAMHI_AUX)."""
    s = "".join(ch for ch in unicodedata.normalize("NFKD", raw or "") if not unicodedata.combining(ch))
    s = re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")
    if not s:
        raise ValueError("Escribe un nombre para la tabla auxiliar.")
    if not _NAME_RE.match(s) or s.lower() == META_TABLE:
        raise ValueError(f"Nombre inválido: '{s}'.")
    return s


def _target(engine=None):
    """(engine, esquema, descripción). Con engine de PostgreSQL: esquema data_aux_prod; sin él, SQLite local."""
    if engine is not None and engine.dialect.name == "postgresql":
        return engine, AUX_SCHEMA, f"{engine.url.database}.{AUX_SCHEMA}"
    from sqlalchemy import create_engine
    os.makedirs(AUX_DIR, exist_ok=True)
    return create_engine("sqlite:///" + os.path.abspath(AUX_DB).replace("\\", "/")), None, f"local ({AUX_DB})"


def _full(schema: Optional[str], name: str) -> str:
    return f"{_qi(schema)}.{_qi(name)}" if schema else _qi(name)


def _exists(conn, schema: Optional[str], name: str) -> bool:
    from sqlalchemy import inspect
    return inspect(conn).has_table(name, schema=schema)


def read_source(content: bytes, filename: str, sheet: Optional[str] = None) -> Tuple[pd.DataFrame, List[str], str]:
    """Excel o CSV como texto. Devuelve (tabla, hojas, hoja usada)."""
    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xlsm", ".xls")) or content[:4] == b"PK\x03\x04":
        xls = pd.ExcelFile(io.BytesIO(content))
        use = sheet if sheet in xls.sheet_names else xls.sheet_names[0]
        df = xls.parse(use, dtype=str)
        sheets = xls.sheet_names
    else:
        from core.client_csv_compare import read_client_csv
        df, sheets, use = read_client_csv(content), [], ""
    df.columns = [str(c).strip() for c in df.columns]
    # Columnas sin nombre que solo son el índice exportado (Unnamed: 0) o completamente vacías: fuera
    keep = [c for c in df.columns
            if not (c.startswith("Unnamed:") and pd.to_numeric(df[c], errors="coerce").notna().all())
            and df[c].notna().any()]
    df = df[keep]
    return df.astype(object).where(df.notna(), None), sheets, use


def import_table(content: bytes, filename: str, name: str, sheet: Optional[str] = None,
                 exclude: Optional[List[str]] = None, engine=None) -> Dict[str, Any]:
    """Guarda (reemplaza) la tabla auxiliar en data_aux_prod (o local). 'exclude': columnas que NO se guardan
    (ej. datos personales). Solo crea/reemplaza la tabla aux_<nombre> y su fila en _aux_meta."""
    from sqlalchemy import Text, text
    tname = table_name(name)
    df, sheets, used = read_source(content, filename, sheet)
    excluded = [c for c in (exclude or []) if c in df.columns]
    df = df.drop(columns=excluded)
    if df.empty or not len(df.columns):
        raise ValueError("El archivo no tiene filas o columnas utilizables.")
    eng, schema, where = _target(engine)
    meta = _full(schema, META_TABLE)
    with eng.begin() as conn:
        conn.execute(text(f"CREATE TABLE IF NOT EXISTS {meta} (name TEXT PRIMARY KEY, source TEXT, sheet TEXT, "
                          f"rows INTEGER, columns TEXT, excluded TEXT, imported_at TEXT)"))
        df.to_sql(tname, conn, schema=schema, if_exists="replace", index=False, dtype={c: Text() for c in df.columns})
        conn.execute(text(f"DELETE FROM {meta} WHERE name = :n"), {"n": tname})
        conn.execute(text(f"INSERT INTO {meta} VALUES (:n, :s, :sh, :r, :c, :e, :t)"),
                     {"n": tname, "s": filename, "sh": used, "r": int(len(df)),
                      "c": json.dumps(list(df.columns), ensure_ascii=False),
                      "e": json.dumps(excluded, ensure_ascii=False), "t": datetime.now().isoformat(timespec="seconds")})
    return {"name": tname, "rows": int(len(df)), "columns": list(df.columns), "excluded": excluded,
            "sheets": sheets, "sheet": used, "source": filename, "location": where}


def list_tables(engine=None) -> List[Dict[str, Any]]:
    from sqlalchemy import text
    eng, schema, where = _target(engine)
    with eng.connect() as conn:
        if not _exists(conn, schema, META_TABLE):
            return []
        rows = conn.execute(text(f"SELECT name, source, sheet, rows, columns, excluded, imported_at "
                                 f"FROM {_full(schema, META_TABLE)} ORDER BY name")).fetchall()
    return [{"name": r[0], "source": r[1], "sheet": r[2], "rows": r[3], "columns": json.loads(r[4] or "[]"),
             "excluded": json.loads(r[5] or "[]"), "imported_at": r[6], "location": where} for r in rows]


def read_table(name: str, limit: Optional[int] = None, engine=None) -> pd.DataFrame:
    from sqlalchemy import text
    tname = table_name(name)
    eng, schema, _where = _target(engine)
    with eng.connect() as conn:
        if not _exists(conn, schema, tname):
            raise KeyError(f"No existe la tabla auxiliar '{tname}'.")
        sql = f"SELECT * FROM {_full(schema, tname)}" + (f" LIMIT {int(limit)}" if limit else "")
        df = pd.read_sql_query(text(sql), conn)
    return df.astype(object).where(df.notna(), None)


def preview_columns(content: bytes, filename: str, sheet: Optional[str] = None) -> Dict[str, Any]:
    """Columnas del archivo antes de importarlo (para elegir cuáles excluir)."""
    df, sheets, used = read_source(content, filename, sheet)
    cols = []
    for c in df.columns:
        vals = df[c].dropna().astype(str)
        cols.append({"column": c, "filled": int(len(vals)), "distinct": int(vals.nunique()),
                     "examples": list(dict.fromkeys(vals.tolist()))[:3]})
    return {"rows": int(len(df)), "sheets": sheets, "sheet": used, "columns": cols}


# ---------------------------------------------------------------------------
# Cruce con el producto
# ---------------------------------------------------------------------------

def split_rules(rules: Optional[List[str]], cfgs: Optional[List[Dict[str, Any]]]) -> Tuple[List[str], List[str]]:
    """(antes del cruce, después). Después van las reglas que usan una columna que agrega la tabla auxiliar (antes
    no existe) y los renombres de la clave (.replace({...})), escritos con el nombre ya publicado."""
    added = {d for c in cfgs or [] for d in (c.get("columns") or {}).values() if d}
    keys = {c.get("df_key") for c in cfgs or []}
    pre, post = [], []
    for r in rules or []:
        used = set(re.findall(r"\['([^']+)'\]", r))
        (post if used & added or (used & keys and ".replace({" in r) else pre).append(r)
    return pre, post


def norm_key(v: Any) -> str:
    s = "".join(ch for ch in unicodedata.normalize("NFKD", str(v)) if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", s).strip().lower()


def apply_enrichment(df: pd.DataFrame, cfg: Dict[str, Any], aux: Optional[pd.DataFrame] = None, engine=None
                     ) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Agrega al producto las columnas de la tabla auxiliar, cruzando por la clave. No modifica la migración:
    trabaja sobre la copia del producto. Devuelve (producto enriquecido, estadísticas del cruce)."""
    df_key, aux_key = cfg.get("df_key"), cfg.get("aux_key")
    columns: Dict[str, str] = {k: v for k, v in (cfg.get("columns") or {}).items() if k and v}
    stats: Dict[str, Any] = {"table": cfg.get("table"), "df_key": df_key, "aux_key": aux_key}
    if aux is None:
        aux = read_table(cfg.get("table") or "", engine=engine)
    if df_key not in df.columns:
        stats["error"] = f"El producto no tiene la columna '{df_key}' para cruzar."
        return df, stats
    missing = [c for c in [aux_key] + list(columns) if c not in aux.columns]
    if missing:
        stats["error"] = f"La tabla auxiliar no tiene: {', '.join(map(str, missing))}."
        return df, stats

    aux = aux.copy()
    aux["_k"] = aux[aux_key].map(lambda v: None if v is None else str(v).strip())
    aux = aux[aux["_k"].notna() & (aux["_k"] != "")]
    exact = {k: i for i, k in zip(aux.index, aux["_k"]) }
    by_norm: Dict[str, Any] = {}
    ambiguous = set()
    for i, k in zip(aux.index, aux["_k"]):
        n = norm_key(k)
        if n in by_norm and aux.at[by_norm[n], "_k"] != k:
            ambiguous.add(n)
        by_norm.setdefault(n, i)
    aliases = {str(a).strip(): str(b).strip() for a, b in (cfg.get("aliases") or {}).items() if str(a).strip()}

    how: Dict[str, Tuple[str, Any]] = {}
    for v in pd.unique(df[df_key].dropna().astype(str)):
        key = v.strip()
        if key in aliases and aliases[key] in exact:
            how[v] = ("equivalencia", exact[aliases[key]])
        elif key in exact:
            how[v] = ("exacto", exact[key])
        elif norm_key(key) in by_norm and norm_key(key) not in ambiguous:
            how[v] = ("normalizado", by_norm[norm_key(key)])
        else:
            how[v] = ("sin cruce", None)

    out = df.copy()
    # Fila auxiliar que corresponde a cada fila del producto (None = sin cruce). Lista, no Series: pandas
    # convertiría None en NaN.
    idx = [None if v is None or (isinstance(v, float) and pd.isna(v)) else how.get(str(v), ("", None))[1]
           for v in out[df_key]]
    matched = pd.Series([i is not None for i in idx], index=out.index)
    empty_values = cfg.get("empty_values") or {}
    for src, dst in columns.items():
        empty_value = empty_values.get(src, cfg.get("empty_value"))
        vals = pd.Series([None if i is None or aux.at[i, src] is None else str(aux.at[i, src]).strip() for i in idx], index=out.index, dtype=object)
        if empty_value not in (None, ""):
            blank = vals.isna() | (vals.astype(str).str.strip() == "")
            vals = vals.where(~(matched & blank), empty_value)
        out[dst] = vals.where(vals.notna() & (vals != ""), NO_DATA)  # igual que enrich_from_aux del robot
    if cfg.get("use_aux_name"):
        out[df_key] = [aux.at[i, "_k"] if i is not None else v for i, v in zip(idx, out[df_key])]

    kinds = [k for k, _ in how.values()]
    stats.update({
        "keys": len(how), "exacto": kinds.count("exacto"), "normalizado": kinds.count("normalizado"),
        "equivalencia": kinds.count("equivalencia"), "sin_cruce": kinds.count("sin cruce"),
        "unmatched": sorted(v for v, (k, _) in how.items() if k == "sin cruce")[:200],
        "normalized_examples": [(v, aux.at[i, "_k"]) for v, (k, i) in how.items() if k == "normalizado"][:15],
        "rows_without_match": int((~matched).sum()), "added_columns": list(columns.values()),
    })
    return out, stats


def apply_enrichments(df: pd.DataFrame, cfgs: List[Dict[str, Any]], cache: Optional[Dict[str, pd.DataFrame]] = None,
                      engine=None) -> Tuple[pd.DataFrame, List[Dict[str, Any]]]:
    cache = {} if cache is None else cache
    all_stats = []
    for cfg in cfgs or []:
        t = cfg.get("table") or ""
        try:
            if t not in cache:
                cache[t] = read_table(t, engine=engine)
            df, st = apply_enrichment(df, cfg, cache[t])
        except Exception as exc:
            st = {"table": t, "error": f"{type(exc).__name__}: {exc}"}
        all_stats.append(st)
    return df, all_stats


# ---------------------------------------------------------------------------
# Configuración automática del cruce
# ---------------------------------------------------------------------------

# Marca del CSV para "sin dato". En la tabla va '.' y no NULL: el MERGE de Product_Base empareja por los textos y
# NULL nunca empata, así que cada ejecución volvería a insertar esas filas.
NO_DATA = "."
_EMPTY_MARKS = {"", ".", "n.d.", "nd", "n.d", "s/d", "sin dato", "-", "none", "nan", "null"}


def snake_name(header: str) -> str:
    s = "".join(ch for ch in unicodedata.normalize("NFKD", str(header)) if not unicodedata.combining(ch)).lower()
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_") or "columna"


def _matcher(values) -> Tuple[Dict[str, str], Dict[str, str]]:
    exact, by_norm = {}, {}
    for v in values:
        if v is None or (isinstance(v, float) and pd.isna(v)):
            continue
        k = str(v).strip()
        if k:
            exact.setdefault(k, k)
            by_norm.setdefault(norm_key(k), k)
    return exact, by_norm


def _find(v, exact, by_norm, aliases=None):
    k = str(v).strip()
    if aliases and k in aliases and aliases[k] in exact:
        return aliases[k]
    return exact.get(k) or by_norm.get(norm_key(k))


def suggest_enrichment(product: pd.DataFrame, aux: pd.DataFrame, ref: Optional[pd.DataFrame] = None,
                       product_headers: Optional[List[str]] = None, table: str = "") -> Dict[str, Any]:
    """Arma el cruce solo:
    1) clave: la columna de texto del producto cuyos valores más aparecen en alguna columna de la tabla auxiliar;
    2) equivalencias: para valores sin cruce, el nombre más parecido de la tabla auxiliar (si es muy parecido);
    3) columnas: con la tabla de referencia (el producto a lograr), cada columna que nos falta se asigna a la
       columna auxiliar que coincide, clave por clave, con sus valores. Nombre y encabezado salen de la referencia."""
    import difflib
    notes: List[str] = []
    aux = aux.astype(object).where(aux.notna(), None)
    # 1) Clave
    best = None
    text_cols = [c for c in product.columns if product[c].dtype == object]
    aux_sets = {c: _matcher(aux[c].dropna().unique()) for c in aux.columns}
    for pc in text_cols:
        vals = [v for v in product[pc].dropna().unique() if str(v).strip()]
        if not vals or len(vals) > 50_000:
            continue
        for ac, (ex, bn) in aux_sets.items():
            hits = sum(1 for v in vals if _find(v, ex, bn))
            score = hits / len(vals)
            if hits and (best is None or (score, hits) > (best[2], best[3])):
                best = (pc, ac, score, hits, len(vals))
    if not best or best[2] < 0.5:
        return {"ok": False, "error": "No encontré una columna del producto cuyos valores estén en la tabla auxiliar."}
    df_key, aux_key, score, hits, total = best
    notes.append(f"Clave: {df_key} ↔ {aux_key} ({hits} de {total} valores cruzan directo).")
    ex, bn = aux_sets[aux_key]

    # 2) Equivalencias para lo que no cruza (nombre muy parecido en la tabla auxiliar)
    aliases: Dict[str, str] = {}
    doubtful: List[Dict[str, Any]] = []
    norm_list = list(bn)

    def station_type(n: str) -> Tuple[str, str, str]:
        """(nombre base, sufijo _m/_h, tipo entre paréntesis): con otro sufijo o tipo es OTRO registro."""
        paren = "".join(re.findall(r"\(([^)]*)\)", n))
        base = re.sub(r"\([^)]*\)", "", n).strip()
        m = re.search(r"_([a-z])\b", base)
        return re.sub(r"_[a-z]\b", "", base).strip(), (m.group(1) if m else ""), paren

    for v in sorted({str(v).strip() for v in product[df_key].dropna().unique()}):
        if not v or _find(v, ex, bn):
            continue
        cand = difflib.get_close_matches(norm_key(v), norm_list, n=1, cutoff=0.6)
        if not cand:
            doubtful.append({"value": v, "candidate": None, "ratio": 0})
            continue
        # Automática solo si es el mismo nombre salvo signos/espacios ('Alcantarí Aeropuerto' = 'Alcantarí_Aeropuerto');
        # un parecido (ej. Cotagaita_m vs Cotagaita_h) puede ser OTRA estación: queda como sugerencia
        if re.sub(r"[^0-9a-z]", "", norm_key(v)) == re.sub(r"[^0-9a-z]", "", cand[0]):
            aliases[v] = bn[cand[0]]
        else:
            # Candidato solo si comparte sufijo y tipo, y el nombre base se parece de verdad
            (b1, s1, p1), (b2, s2, p2) = station_type(norm_key(v)), station_type(cand[0])
            base_ratio = difflib.SequenceMatcher(None, b1, b2).ratio()
            good = (s1, p1) == (s2, p2) and base_ratio >= 0.85
            doubtful.append({"value": v, "candidate": bn[cand[0]] if good else None, "ratio": round(base_ratio, 2) if good else 0})
    if aliases:
        notes.append(f"{len(aliases)} equivalencia(s) automáticas por nombre muy parecido.")
    if doubtful:
        notes.append(f"{len(doubtful)} valor(es) sin cruce seguro: revísalos en equivalencias manuales.")

    columns: Dict[str, str] = {}
    headers: Dict[str, str] = {}
    empty_values: Dict[str, str] = {}
    quality = 0.0
    if ref is None or ref.empty:
        notes.append("Sin tabla de referencia conectada no sé qué columnas agregar: elígelas a mano.")
    else:
        # Columna de la referencia que tiene la clave (ej. 'Estación - Nombre')
        ref_key, ref_best = None, 0.0
        for rc in ref.columns:
            vals = [v for v in ref[rc].dropna().unique() if str(v).strip()]
            if not vals or len(vals) > 50_000:
                continue
            s = sum(1 for v in vals if _find(v, ex, bn)) / len(vals)
            if s > ref_best:
                ref_key, ref_best = rc, s
        if not ref_key or ref_best < 0.5:
            notes.append("La tabla de referencia no tiene una columna con los mismos valores de la clave.")
        else:
            have = {norm_key(h) for h in (product_headers or [])}
            r = ref.copy()
            r["_aux"] = [_find(v, ex, bn) for v in r[ref_key]]
            r = r[r["_aux"].notna()].drop_duplicates(subset=["_aux"])
            aux_by_key = aux.assign(_k=aux[aux_key].map(lambda v: None if v is None else str(v).strip())) \
                            .drop_duplicates(subset=["_k"]).set_index("_k")
            r = r[r["_aux"].isin(aux_by_key.index)]
            scores = []
            agreement: List[float] = []
            for rc in ref.columns:
                if rc == ref_key or norm_key(rc) in have:
                    continue
                ref_vals = r[rc].map(lambda v: "" if v is None else norm_key(v))
                if (ref_vals == "").all() or ref_vals.nunique() > max(50, len(r) * 0.9):
                    continue  # vacía o casi única por fila (medidas, fechas): no viene de un catálogo
                for ac in aux.columns:
                    if ac == aux_key:
                        continue
                    aux_vals = aux_by_key.loc[r["_aux"], ac].map(lambda v: "" if v is None else norm_key(v)).values
                    agree = sum(1 for a, b in zip(aux_vals, ref_vals) if a == b or (a == "" and b in _EMPTY_MARKS))
                    filled = sum(1 for a in aux_vals if a != "")
                    if len(r) >= 3 and filled:
                        scores.append((agree / len(r), filled, rc, ac))
            used_r, used_a = set(), set()
            for sc, _filled, rc, ac in sorted(scores, reverse=True):
                if sc < 0.8 or rc in used_r or ac in used_a:
                    continue
                used_r.add(rc); used_a.add(ac)
                agreement.append(sc)
                columns[ac] = snake_name(rc)
                headers[ac] = rc
                notes.append(f"{rc!s} ← {ac} (coincide en {sc:.0%} de {len(r)} claves).")
                # ¿La referencia escribe algo cuando el catálogo está vacío?
                ref_vals = r[rc].map(lambda v: "" if v is None else str(v).strip())
                aux_vals = aux_by_key.loc[r["_aux"], ac].map(lambda v: "" if v is None else str(v).strip()).values
                # Solo marcas de vacío ('n.d.'): si ahí hay un valor real, el catálogo está incompleto, no es una marca.
                # '.' se deja vacío: el CSV ya lo escribe así.
                marks = [b for a, b in zip(aux_vals, ref_vals) if a == "" and (norm_key(b) in _EMPTY_MARKS or b == ".")]
                mark = max(set(marks), key=marks.count) if marks else ""
                empty_values[ac] = "" if mark == "." else mark
                if empty_values[ac]:
                    notes.append(f"{rc!s} vacío en el catálogo = '{mark}' en la referencia.")
            # En el orden de la referencia
            order = {rc: i for i, rc in enumerate(ref.columns)}
            columns = dict(sorted(columns.items(), key=lambda kv: order.get(headers[kv[0]], 0)))
            quality = sum(agreement) / len(agreement) if agreement else 0.0
            missing = [rc for rc in ref.columns if rc not in used_r and rc != ref_key and norm_key(rc) not in have]
            if missing:
                notes.append("Columnas de la referencia que la tabla auxiliar no explica: " + ", ".join(map(str, missing)))
    return {"ok": True, "table": table, "df_key": df_key, "aux_key": aux_key, "columns": columns, "headers": headers,
            "agreement": round(quality, 3), "key_match": round(score, 3), "aliases": aliases, "doubtful": doubtful, "use_aux_name": True,
            "empty_values": empty_values, "empty_value": "" if empty_values else "n.d.", "notes": notes}
