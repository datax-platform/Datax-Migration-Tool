"""Comparar lo que sugiere la herramienta contra lo publicado en DB_DATA_CORE (herramienta interna donde
se procesan los cubos; sus valores coinciden con el CSV que recibe el cliente en Analyze).

Referencia publicada: DB_DATA_CORE
    catalog.dataset (cod_spim = código del cubo, igual a data_base.db_code en platform_db)
    raw."d_<dataset_id>" = el CSV publicado (encabezados de Analyze + datos)

Origen: la tabla de migración del reporte (report.storage_table en DATA_DB_<PAIS>).

Todo es de SOLO LECTURA (SELECT). No escribe en ninguna base.

Cómo empareja columnas: por VALORES, no por nombre. Para cada columna de migración (nv1, nv2...) se
busca la columna publicada que contiene la mayor parte de sus valores distintos (normalizados: sin tildes,
minúsculas, sin códigos [123] ni unidades entre paréntesis). Si los valores de una columna aparecen en los
ENCABEZADOS publicados (ej. 'MÍN.' -> 'Precio Min Bs/Kg') es un pivot (T2).
"""

import re
import unicodedata
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from sqlalchemy import text

TECHNICAL = {"id", "fecha_creacion", "fecha_modificacion", "observations", "robot", "file"}
TIME_HEADERS = {"fecha", "ano", "anio", "mes", "dia", "trimestre", "semestre", "semana", "periodo"}
NUMERIC_TYPES = ("numeric", "integer", "bigint", "double precision", "real", "smallint", "decimal")
DISTINCT_LIMIT = 4000
MATCH_THRESHOLD = 0.3
KNOWN_FACTORS = [
    (1.0, "igual (x1)"), (1000.0, "x1000 (T12 escala)"), (1_000_000.0, "x1.000.000 (T12 escala)"),
    (0.001, "÷1000"), (6.86, "x6.86 (T4 US$ -> Bs)"), (1 / 6.86, "÷6.86 (T4 Bs -> US$)"),
    (6860.0, "x1000 y x6.86 (T12 + T4)"), (1000 / 6.86, "x1000 y ÷6.86 (T12 + T4)"), (-1.0, "signo invertido"),
    (100.0, "x100 (porcentaje)"), (0.01, "÷100 (porcentaje)"),
]


# Tipo de cambio histórico (T4 dinámico): Analyze convierte Bs -> US$ con el tipo de cambio de COMPRA del BCB
# vigente en la fecha del dato (verificado contra el CSV que recibe el cliente en Analyze, SPIM_1053_BMXD: 6.86 hasta
# may-2026, luego 9.76, 12.15, 12.02...). La serie está publicada en el cubo SPIM_1073_IMTCVUFV.
FX_CUBE = "SPIM_1073_IMTCVUFV"
FX_INDICATOR = "Tipo de Cambio de Compra en el BCB"
FX_DIV = "fx_div"   # valor ÷ TC del día (Bs -> US$)
FX_MUL = "fx_mul"   # valor x TC del día (US$ -> Bs)
FX_LABELS = {FX_DIV: "÷ TC compra BCB de la fecha (T4 histórico, Bs -> US$)",
             FX_MUL: "x TC compra BCB de la fecha (T4 histórico, US$ -> Bs)"}
_FX_CACHE: Dict[str, Any] = {}


def historic_usd_rate(core_engine) -> Optional[pd.Series]:
    """Serie diaria (fecha 'YYYY-MM-DD' -> Bs por US$) con el TC de compra del BCB, rellenando días sin dato
    con el último valor conocido. None si no está publicada."""
    key = str(core_engine.url)
    if key in _FX_CACHE:
        return _FX_CACHE[key]
    serie = None
    try:
        ds = published_dataset(core_engine, FX_CUBE)
        if ds:
            names = {_ident(c["name"]): c["name"] for c in ds["columns"]}
            fecha, ind, val = names.get("fecha"), names.get("indicador"), names.get("indice")
            if fecha and ind and val:
                with core_engine.connect() as c:
                    df = pd.read_sql_query(text(
                        f"SELECT {_q(fecha)} AS f, {_q(val)} AS v FROM raw.{_q(ds['table'][1])} WHERE {_q(ind)} = :i"),
                        c, params={"i": FX_INDICATOR})
                df["f"] = pd.to_datetime(df["f"], errors="coerce")
                df["v"] = pd.to_numeric(df["v"], errors="coerce")
                df = df.dropna().drop_duplicates("f").set_index("f")["v"].sort_index()
                if not df.empty:
                    full = df.reindex(pd.date_range(df.index.min(), df.index.max(), freq="D")).ffill()
                    serie = pd.Series(full.values, index=full.index.strftime("%Y-%m-%d"))
    except Exception:
        serie = None
    _FX_CACHE[key] = serie
    return serie


def _ident(name: str) -> str:
    clean = _strip_accents(str(name or "")).lower()
    clean = re.sub(r"[^a-z0-9_]", "_", clean)
    return re.sub(r"_+", "_", clean).strip("_")


def _strip_accents(s: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch))


def norm_value(v: Any) -> str:
    """'[401] Producción (Bs./kg.)' -> 'produccion'; 'los POZOS ' -> 'los pozos'."""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    s = _strip_accents(str(v)).lower().strip()
    s = re.sub(r"^\s*\[[^\]]*\]\s*", "", s)          # códigos [123]
    s = re.sub(r"\s*\([^)]*\)\s*$", "", s)            # unidad final (Bs./kg.)
    s = re.sub(r"\s*\(\d+\)\s*", " ", s)              # notas (3)
    s = re.sub(r"[^a-z0-9%$/]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _tokens(s: str) -> set:
    return {t for t in re.split(r"[^a-z0-9%$]+", norm_value(s)) if t}


def core_engine_from(engine):
    from sqlalchemy import create_engine
    if engine is None:
        return None
    try:
        return create_engine(engine.url.set(database="DB_DATA_CORE"), connect_args={"connect_timeout": 5})
    except Exception:
        return None


def _q(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def report_targets(engine, report_code: str) -> Tuple[List[str], Optional[Tuple[str, str]]]:
    """Cubos (data_base_report.db_code) y tabla de migración (schema, tabla) del reporte."""
    with engine.connect() as c:
        cubes = [r[0] for r in c.execute(
            text("SELECT DISTINCT db_code FROM data_base_report WHERE report_code = :c ORDER BY 1"), {"c": report_code})]
        st = c.execute(text("SELECT storage_table FROM report WHERE code = :c LIMIT 1"), {"c": report_code}).scalar()
    table = None
    if st:
        parts = [p.strip() for p in str(st).replace('"', "").split(";", 1)]
        table = (parts[0], parts[1]) if len(parts) == 2 else ("public", parts[0])
    return cubes, table


def published_dataset(core_engine, cube: str) -> Optional[Dict[str, Any]]:
    with core_engine.connect() as c:
        row = c.execute(text("SELECT dataset_id, cod_spim, name FROM catalog.dataset WHERE cod_spim = :c"),
                        {"c": cube}).fetchone()
        if not row:
            return None
        cols = c.execute(text("""SELECT column_name, data_type FROM information_schema.columns
                                 WHERE table_schema = 'raw' AND table_name = :t ORDER BY ordinal_position"""),
                         {"t": f"d_{row[0]}"}).fetchall()
        if not cols:
            return None
        rows = c.execute(text(f'SELECT count(*) FROM raw.{_q("d_" + str(row[0]))}')).scalar()
    return {"dataset_id": row[0], "cube": row[1], "name": row[2], "table": ("raw", f"d_{row[0]}"),
            "columns": [{"name": n, "type": t} for n, t in cols], "rows": rows}


def _distinct(conn, table: Tuple[str, str], col: str) -> List[str]:
    sql = f"SELECT DISTINCT {_q(col)} FROM {_q(table[0])}.{_q(table[1])} WHERE {_q(col)} IS NOT NULL LIMIT {DISTINCT_LIMIT}"
    return [r[0] for r in conn.execute(text(sql))]


def _factor_label(ratio) -> str:
    if ratio in FX_LABELS:
        return FX_LABELS[ratio]
    for f, label in KNOWN_FACTORS:
        if abs(ratio - f) <= abs(f) * 0.003:
            return label
    if ratio and 0 < ratio < 1:
        return f"÷{1 / ratio:.4g} (factor aprendido de los datos)"
    return f"x{ratio:.4g} (factor aprendido de los datos)"


def compare_report(
    report_code: str,
    engine,
    data_engine,
    repo_paths: List[str],
    suggestions: Optional[List[Dict[str, Any]]] = None,
    core_engine=None,
) -> Dict[str, Any]:
    core_engine = core_engine or core_engine_from(engine)
    cubes, table = report_targets(engine, report_code)
    if not table:
        return {"ok": False, "message": "El reporte no tiene storage_table en platform_db."}
    datasets = [d for d in (published_dataset(core_engine, cb) for cb in cubes) if d]
    if not datasets:
        return {"ok": False, "message": f"Ningún cubo del reporte ({', '.join(cubes) or 'sin cubo'}) está publicado en DB_DATA_CORE."}

    with data_engine.connect() as c:
        mig_cols = c.execute(text("""SELECT column_name, data_type FROM information_schema.columns
                                     WHERE table_schema = :s AND table_name = :t ORDER BY ordinal_position"""),
                             {"s": table[0], "t": table[1]}).fetchall()
        mig_cols = [(n, t) for n, t in mig_cols if n.lower() not in TECHNICAL]
        if not mig_cols:
            return {"ok": False, "message": f"No existe la tabla de migración {table[0]}.{table[1]} en DATA_DB."}
        mig_text = [n for n, t in mig_cols if not t.startswith(NUMERIC_TYPES) and t != "date" and n.lower() != "fecha"]
        mig_vals = {n: _distinct(c, table, n) for n in mig_text}

    best = None
    for ds in datasets:
        res = _compare_with_dataset(report_code, table, mig_cols, mig_vals, ds, core_engine, data_engine)
        if best is None or res["_score"] > best["_score"]:
            best = res
    best.pop("_score", None)
    best["cubes"] = cubes
    best["migration_table"] = f"{table[0]}.{table[1]}"
    if suggestions is not None:
        best["verdicts"] = judge_suggestions(suggestions, best)
        dims = [v for v in best["verdicts"] if v["kind"] == "dimension"]
        hits = sum(1 for v in dims if v["verdict"] in ("igual", "igual (excluida)"))
        best["accuracy"] = {"dimensions": len(dims), "hits": hits,
                            "pct": round(100 * hits / len(dims)) if dims else None}
    best["ok"] = True
    return best


def _compare_with_dataset(report_code, table, mig_cols, mig_vals, ds, core_engine, data_engine) -> Dict[str, Any]:
    pub_cols = ds["columns"]
    pub_time = [p["name"] for p in pub_cols if _ident(p["name"]) in TIME_HEADERS]
    pub_num = [p["name"] for p in pub_cols if p["type"].startswith(NUMERIC_TYPES) and p["name"] not in pub_time]
    pub_text = [p["name"] for p in pub_cols if p["name"] not in pub_time and p["name"] not in pub_num]
    with core_engine.connect() as c:
        pub_vals = {p: _distinct(c, ds["table"], p) for p in pub_text}

    mig_norm = {m: {norm_value(v) for v in vals} - {""} for m, vals in mig_vals.items()}
    pub_norm = {p: {norm_value(v) for v in vals} - {""} for p, vals in pub_vals.items()}

    # 1. Emparejar por valores (contención de los valores de migración en la columna publicada)
    pairs = []
    for m, mv in mig_norm.items():
        if not mv:
            continue
        for p, pv in pub_norm.items():
            inter = len(mv & pv)
            if inter:
                pairs.append((inter / len(mv), inter / max(len(pv), 1), m, p))
    pairs.sort(reverse=True)
    matches: Dict[str, Dict[str, Any]] = {}
    used_pub = set()
    for cont, cover, m, p in pairs:
        if cont < MATCH_THRESHOLD or m in matches or p in used_pub:
            continue
        matches[m] = {"published": p, "containment": round(cont, 3), "coverage": round(cover, 3),
                      "examples": [(v, next((x for x in pub_vals[p] if norm_value(x) == norm_value(v)), None))
                                   for v in mig_vals[m][:40] if norm_value(v) in pub_norm[p]][:3]}
        used_pub.add(p)

    # 2. Pivot (T2): los valores de la columna aparecen en los encabezados publicados
    pivots: Dict[str, Dict[str, Any]] = {}
    header_tokens = {h: _tokens(h) for h in pub_num}
    for m, mv in mig_norm.items():
        if m in matches or not (2 <= len(mv) <= 15):
            continue
        hits = {}
        for v in mv:
            vt = _tokens(v)
            if not vt:
                continue
            found = [h for h, ht in header_tokens.items() if vt <= ht or any(t in ht for t in vt if len(t) >= 3)]
            if found:
                hits[v] = found
        if len(hits) >= 2:
            pivots[m] = {"values_in_headers": hits}

    # 3. Hechos: valor de migración vs columnas numéricas publicadas, en una fecha común y misma clave
    # Columnas que pueden separar hechos mezclados en valor (metrica, nv2 'Costo'/'Energía'...)
    split_cols = list(pivots) + [m for m, mv in mig_norm.items() if m not in matches and m not in pivots
                                 and 2 <= len(mv) <= 20]
    facts = _compare_facts(table, ds, matches, split_cols, pub_num, pub_time, data_engine, core_engine)

    unmatched_pub = [p for p in pub_text if p not in used_pub]
    score = sum(v["containment"] for v in matches.values()) + len(pivots) * 0.5 + (facts.get("matched_columns", 0))
    return {
        "_score": score,
        "dataset": {"id": ds["dataset_id"], "cube": ds["cube"], "name": ds["name"], "rows": ds["rows"],
                    "headers": [p["name"] for p in pub_cols]},
        "time_headers": pub_time,
        "matches": matches,
        "pivots": pivots,
        "facts": facts,
        "published_unmatched": unmatched_pub,
        "migration_columns": [n for n, _ in mig_cols],
    }


def _sig(x: float, digits: int = 4) -> float:
    return float(f"{x:.{digits}g}")


def _ratio_stats(sub: pd.DataFrame, dp: pd.DataFrame, kcols: List[str], n: str,
                 max_values: int = 20000, fx: Optional[Dict[str, float]] = None) -> Optional[Dict[str, Any]]:
    """Qué parte de los valores publicados de la columna n aparece como valor x factor en la migración,
    dentro de la misma fecha y clave. Compara CONJUNTOS (no fila a fila), así no importa si Analyze tiene
    dimensiones que no emparejamos."""
    pub = dp[kcols + [n]].copy()
    pub[n] = pd.to_numeric(pub[n], errors="coerce")
    pub = pub[pub[n].notna() & (pub[n] != 0)]
    mig = sub[kcols + ["valor"]]
    mig = mig[mig["valor"].notna() & (mig["valor"] != 0)]
    if len(pub) < 3 or mig.empty:
        return None
    if len(pub) > max_values:
        pub = pub.sample(max_values, random_state=1)
    mig_groups = {k: g["valor"].to_numpy() for k, g in mig.groupby(kcols)}
    pub_groups = [(k, g[n].to_numpy()) for k, g in pub.groupby(kcols) if k in mig_groups]
    total = sum(len(v) for _, v in pub_groups)
    if total < 3:
        return None
    import numpy as np
    # Factor aprendido: grupos con un solo valor en la migración dan un cociente sin ambigüedad
    learned = Counter()
    for k, pv in pub_groups:
        mv = np.unique(mig_groups[k])
        if len(mv) == 1:
            learned.update(_sig(v / mv[0]) for v in pv)
    factors = [f for f, _ in KNOWN_FACTORS]
    if learned:
        lf = learned.most_common(1)[0][0]
        if all(abs(lf - f) > abs(f) * 0.003 for f in factors):
            factors.append(lf)
    if fx:
        factors += [FX_DIV, FX_MUL]

    def _mult(f, k):
        if f not in FX_LABELS:
            return f
        rate = fx.get(k[0] if isinstance(k, tuple) else k)   # kcols[0] es la fecha '_f'
        if not rate:
            return None
        return 1 / rate if f == FX_DIV else rate

    known = {f for f, _ in KNOWN_FACTORS}
    best = None
    for f in factors:
        # En empate, el TC histórico (regla real de Analyze) gana a un factor aprendido constante
        prefer = f in FX_LABELS and best is not None and best[0] not in known and best[0] not in FX_LABELS
        hits = 0
        for k, pv in pub_groups:
            mult = _mult(f, k)
            if mult is None:
                continue
            cand = np.sort(mig_groups[k] * mult)
            idx = np.clip(np.searchsorted(cand, pv), 1, len(cand) - 1) if len(cand) > 1 else np.zeros(len(pv), int)
            near = np.minimum(np.abs(cand[idx] - pv), np.abs(cand[idx - 1] - pv)) if len(cand) > 1 else np.abs(cand[0] - pv)
            # Tolerancia: 0,5% relativo o el redondeo a 2 decimales que usa Analyze
            hits += int(np.sum(near <= np.maximum(0.005 * np.abs(pv), 0.0051)))
        if best is None or hits > best[1] or (prefer and hits == best[1]):
            best = (f, hits)
    return {"factor": best[0], "agreement": round(best[1] / total, 3), "rows": int(total)}


def _compare_facts(table, ds, matches, split_cols, pub_num, pub_time, data_engine, core_engine) -> Dict[str, Any]:
    if not pub_num:
        return {"message": "El dataset publicado no tiene columnas numéricas."}
    fecha_pub = next((t for t in pub_time if _ident(t) == "fecha"), None)
    if not fecha_pub:
        return {"message": "El dataset publicado no tiene columna Fecha para alinear."}
    try:
        with data_engine.connect() as c:
            mig_dates = {str(r[0])[:10] for r in c.execute(text(
                f"SELECT DISTINCT fecha FROM {_q(table[0])}.{_q(table[1])} ORDER BY fecha DESC LIMIT 60"))}
        with core_engine.connect() as c:
            pub_dates = {str(r[0])[:10] for r in c.execute(text(
                f"SELECT DISTINCT {_q(fecha_pub)} FROM {_q(ds['table'][0])}.{_q(ds['table'][1])} ORDER BY 1 DESC LIMIT 400"))}
    except Exception as exc:
        return {"message": f"No se pudieron leer las fechas: {type(exc).__name__}"}
    common = sorted(mig_dates & pub_dates, reverse=True)[:10]
    if not common:
        return {"message": "No hay fechas en común entre la migración y lo publicado (revisa si la fecha se corre, T5)."}

    keys = [(m, info["published"]) for m, info in matches.items()]
    mig_sel = ", ".join(_q(x) for x in dict.fromkeys([m for m, _ in keys] + list(split_cols) + ["fecha", "valor"]))
    pub_sel = ", ".join(_q(x) for x in [p for _, p in keys] + [fecha_pub] + pub_num)
    with data_engine.connect() as c:
        dm = pd.read_sql_query(text(f"SELECT {mig_sel} FROM {_q(table[0])}.{_q(table[1])} WHERE fecha::text LIKE ANY(:d)"),
                               c, params={"d": [d + "%" for d in common]})
    with core_engine.connect() as c:
        dp = pd.read_sql_query(text(f"SELECT {pub_sel} FROM {_q(ds['table'][0])}.{_q(ds['table'][1])} "
                                    f"WHERE {_q(fecha_pub)}::text LIKE ANY(:d)"), c, params={"d": [d + "%" for d in common]})
    if dm.empty or dp.empty:
        return {"message": "Sin filas en la fecha común."}
    dm["_f"] = dm["fecha"].astype(str).str[:10]
    dp["_f"] = dp[fecha_pub].astype(str).str[:10]
    for m, p in keys:
        dm["_k_" + p] = dm[m].map(norm_value)
        dp["_k_" + p] = dp[p].map(norm_value)
    kcols = ["_f"] + ["_k_" + p for _, p in keys]
    dm["valor"] = pd.to_numeric(dm["valor"], errors="coerce")

    for x in split_cols:
        dm["_s_" + x] = dm[x].map(norm_value)
    serie = historic_usd_rate(core_engine)
    fx = {d: float(serie[d]) for d in common if serie is not None and d in serie.index} or None
    results = []
    for n in pub_num:
        # Sin filtro y, si los hechos van mezclados, filtrando valor por cada valor de las columnas candidatas
        candidates = [(None, None, _ratio_stats(dm, dp, kcols, n, fx=fx))]
        for x in split_cols:
            for g in [v for v in dm["_s_" + x].dropna().unique() if v][:20]:
                candidates.append((x, g, _ratio_stats(dm[dm["_s_" + x] == g], dp, kcols, n, fx=fx)))
        candidates = [cnd for cnd in candidates if cnd[2]]
        if not candidates:
            results.append({"published": n, "rows": 0, "factor": None})
            continue
        x, g, st = max(candidates, key=lambda cnd: (cnd[2]["agreement"] >= 0.8, cnd[2]["agreement"] - (0.02 if cnd[0] else 0),
                                                  cnd[2]["rows"]))
        raw_g = next((v for v in dm[x].dropna().unique() if norm_value(v) == g), g) if x else None
        results.append({"published": n, "rows": st["rows"], "factor": st["factor"],
                        "factor_label": _factor_label(st["factor"]), "agreement": st["agreement"],
                        "filter": {x: raw_g} if x else None})
    matched = sum(1 for r in results if r.get("factor") is not None and r.get("agreement", 0) >= 0.8)
    return {"dates": common, "columns": results, "matched_columns": matched, "split_columns": list(split_cols),
            "keys": [p for _, p in keys]}


def judge_suggestions(suggestions: List[Dict[str, Any]], cmp: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Compara cada sugerencia (src, name, alias, include) con lo publicado."""
    out = []
    pub_idents = {_ident(h): h for h in cmp["dataset"]["headers"]}
    for s in suggestions:
        src = s["src"]
        if src.lower() == "fecha":
            out.append({"src": src, "kind": "tiempo", "ours": s["name"], "published": ", ".join(cmp["time_headers"]),
                        "verdict": "igual" if cmp["time_headers"] else "DB_DATA_CORE no publica fecha"})
            continue
        if src.lower() == "valor":
            cols = [f"{r['published']} ({r.get('factor_label') or 'sin cruce'})" for r in cmp["facts"].get("columns", [])]
            out.append({"src": src, "kind": "hecho", "ours": s["name"] if s.get("include", True) else "excluida",
                        "published": "; ".join(cols) or cmp["facts"].get("message", ""),
                        "verdict": "igual" if _ident(s.get("alias") or s["name"]) in pub_idents or s["name"] in pub_idents
                        else "revisar hechos"})
            continue
        m = cmp["matches"].get(src)
        pv = cmp["pivots"].get(src)
        include = s.get("include", True)
        ours = s["name"] if include else "excluida"
        if m:
            pub = m["published"]
            same = _ident(pub) in (s["name"], _ident(s.get("alias") or ""))
            verdict = ("igual" if same else "nombre distinto") if include else "excluida pero DB_DATA_CORE la publica"
            out.append({"src": src, "kind": "dimension", "ours": ours, "alias": s.get("alias"), "published": pub,
                        "expected_name": _ident(pub), "verdict": verdict, "containment": m["containment"],
                        "examples": m["examples"]})
        elif pv:
            out.append({"src": src, "kind": "dimension", "ours": ours, "published": "pivot (T2): sus valores son columnas",
                        "verdict": "igual (excluida)" if not include else "pivot: no es dimensión",
                        "examples": list(pv["values_in_headers"].items())[:3]})
        else:
            out.append({"src": src, "kind": "dimension", "ours": ours, "published": "-",
                        "verdict": "igual (excluida)" if not include else "DB_DATA_CORE no la publica"})
    return out


def period_rate_dates(dates: pd.Series, frequency: str = "") -> pd.Series:
    """Fecha cuyo TC usa Analyze para cada periodo: el ÚLTIMO día del periodo (mensual -> fin de mes).
    Verificado con SPIM_1053_BMXD: fin de mes coincide en 99.6% de las filas; el día 1 solo en 87%."""
    d = pd.to_datetime(dates, errors="coerce")
    f = (frequency or "").lower().strip()
    if f == "mensual":
        d = d + pd.offsets.MonthEnd(0)
    elif f == "trimestral":
        d = d + pd.offsets.QuarterEnd(0)
    elif f == "semestral":
        d = d.where(d.dt.month > 6, d.apply(lambda x: x.replace(month=6, day=30) if pd.notna(x) else x))
        d = d.where(d.dt.month <= 6, d.apply(lambda x: x.replace(month=12, day=31) if pd.notna(x) else x))
    elif f == "anual":
        d = d + pd.offsets.YearEnd(0)
    return d.dt.strftime("%Y-%m-%d")


def convert_currency(df: pd.DataFrame, date_col: str, amount_col: str, converted_col: str,
                     currency_from: str, currency_to: str, core_engine, frequency: str = "") -> Dict[str, Any]:
    """Agrega converted_col = amount_col convertido con el TC de compra del BCB (DB_DATA_CORE) del último día
    del periodo. Solo para la vista previa: el robot real usa CurrencyExchange. Modifica df y devuelve un resumen."""
    fx = historic_usd_rate(core_engine) if core_engine is not None else None
    if fx is None or date_col not in df.columns or amount_col not in df.columns:
        df[converted_col] = pd.NA
        return {"ok": False, "error": "Sin tipo de cambio en DB_DATA_CORE o faltan columnas de fecha/monto."}
    rate = period_rate_dates(df[date_col], frequency).map(fx)
    amount = pd.to_numeric(df[amount_col], errors="coerce")
    cf, ct = (currency_from or "").upper(), (currency_to or "").upper()
    if (cf, ct) == ("BOB", "USD"):
        df[converted_col] = amount / rate
    elif (cf, ct) == ("USD", "BOB"):
        df[converted_col] = amount * rate
    else:
        df[converted_col] = pd.NA
        return {"ok": False, "error": f"Conversión {cf}->{ct} no soportada en la vista previa (solo BOB<->USD)."}
    no_rate = int((amount.notna() & rate.isna()).sum())
    return {"ok": True, "rows_without_rate": no_rate, "rate_from": fx.index.min(), "rate_to": fx.index.max()}
