"""Comparar el CSV que genera la herramienta contra el CSV que recibe el cliente (exportado de Analyze).

Solo lectura: no escribe nada. Devuelve, por bloques, qué difiere y la corrección sugerida:
- columnas: faltan / sobran / orden;
- tiempo: formato del mes (número o nombre) y si se publica la columna Tiempo;
- periodos: rango y periodos que están solo en uno de los dos;
- dimensiones: valores distintos con su equivalente probable (T9) y el marcador de vacío ('.');
- hechos: montos iguales sobre las filas que cruzan.
"""
from __future__ import annotations

import io
import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

MONTHS_ES = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto",
             "Septiembre", "Octubre", "Noviembre", "Diciembre"]
_MONTH_NUM = {m.lower(): i + 1 for i, m in enumerate(MONTHS_ES)}
_MONTH_NUM["setiembre"] = 9
TIME_NAMES = {"ano", "anio", "mes", "dia", "trimestre", "semestre", "semana", "tiempo", "fecha", "periodo"}
EMPTY_MARKERS = {".", "-", ""}


def _plain(s: Any) -> str:
    s = "".join(ch for ch in unicodedata.normalize("NFKD", str(s)) if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", s).strip().lower()


def read_client_csv(content: bytes) -> pd.DataFrame:
    """Lee el CSV del cliente (';' o ',' y UTF-8 o Latin-1) como texto."""
    for enc in ("utf-8-sig", "latin-1"):
        try:
            text = content.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    first = text.splitlines()[0] if text else ""
    sep = ";" if first.count(";") >= first.count(",") else ","
    return pd.read_csv(io.StringIO(text), sep=sep, dtype=str, keep_default_na=False)


def read_client_file(content: bytes, filename: str = "") -> Tuple[pd.DataFrame, List[str]]:
    """Lee la muestra de Analyze: CSV o Excel (.xlsx/.xls). Devuelve (tabla como texto, avisos)."""
    name = (filename or "").lower()
    notes: List[str] = []
    if name.endswith((".xlsx", ".xlsm", ".xls")) or content[:4] == b"PK\x03\x04":
        df = pd.read_excel(io.BytesIO(content), dtype=str, keep_default_na=False)
        df = df.loc[:, [not str(c).startswith("Unnamed:") or df[c].astype(str).str.strip().ne("").any() for c in df.columns]]
        notes.append("Muestra en Excel: Excel guarda los números como número, así que se pierde su formato de texto "
                     "(ej. Día '01' -> '1', decimales recortados a 15 cifras). Los montos se comparan como número; "
                     "para comparar también el formato exacto usa el CSV exportado de Analyze.")
        return df, notes
    return read_client_csv(content), notes


def map_unique(series: pd.Series, fn) -> pd.Series:
    """series.map(fn) calculando fn UNA vez por valor distinto (los meses, años, estaciones... se repiten miles de
    veces: con muestras grandes esto pasa de segundos a milisegundos). Mismo resultado que series.map(fn)."""
    codes, uniques = pd.factorize(series, use_na_sentinel=True)
    vals = [fn(u) for u in uniques]
    out = pd.Series([None] * len(series), index=series.index, dtype=object)
    if len(series):
        lookup = pd.Series(vals + [fn(None)], dtype=object)
        out = pd.Series(lookup.to_numpy()[codes], index=series.index, dtype=object)
    return out


def _month_number(v: Any) -> Optional[int]:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    s = _plain(v)
    if s.isdigit():
        n = int(s)
        return n if 1 <= n <= 12 else None
    return _MONTH_NUM.get(s)


def _to_num(series: pd.Series) -> pd.Series:
    """'1.795.704.000' / '1795704000' / '346661003.86100386' -> float. El CSV del cliente usa punto decimal."""
    s = series.astype(str).str.strip()
    s = s.where(~s.isin(EMPTY_MARKERS), None)
    return pd.to_numeric(s, errors="coerce")


def _is_numeric_col(series: pd.Series) -> bool:
    vals = series.astype(str).str.strip()
    vals = vals[~vals.isin(EMPTY_MARKERS)]
    if vals.empty:
        return False
    return pd.to_numeric(vals, errors="coerce").notna().mean() >= 0.95


def _period_cols(df: pd.DataFrame) -> Tuple[Optional[str], Optional[str]]:
    names = {_plain(c): c for c in df.columns}
    year = names.get("ano") or names.get("anio") or names.get("año")
    month = names.get("mes")
    return year, month


def _similar(a: str, b: str) -> float:
    pa, pb = _plain(a), _plain(b)
    pa_core = re.sub(r"\s*\([^)]*\)\s*$", "", pa)          # 'Reservas Bancarias (RB)' -> 'reservas bancarias'
    if pa_core == pb or pa == pb:
        return 1.0
    ratio = SequenceMatcher(None, pa_core, pb).ratio()
    ta, tb = set(pa_core.split()), set(pb.split())
    jacc = len(ta & tb) / max(len(ta | tb), 1)
    contain = 1.0 if (pb and pb in pa_core) or (pa_core and pa_core in pb) else 0.0
    return max(ratio, jacc, 0.9 * contain)


SUGGEST_MAX_PAIRS = 40_000  # más pares = minutos de SequenceMatcher (ej. miles de estaciones contra miles)


def _suggest_map(ours: List[str], theirs: List[str]) -> Dict[str, Dict[str, Any]]:
    """Empareja cada valor nuestro que el cliente no tiene con el valor del cliente más parecido (asignación única).
    Con demasiados valores distintos no se intenta (sería lentísimo y poco fiable): se devuelve vacío."""
    if len(ours) * len(theirs) > SUGGEST_MAX_PAIRS:
        return {}
    pairs = sorted(((_similar(o, t), o, t) for o in ours for t in theirs), reverse=True)
    out: Dict[str, Dict[str, Any]] = {}
    used = set()
    for score, o, t in pairs:
        if o in out or t in used or score < 0.45:
            continue
        out[o] = {"to": t, "score": round(score, 2)}
        used.add(t)
    return out


def _map_by_values(o_dim, c_dim, o_pts, c_pts, only_o: List[str], only_c: List[str]) -> Dict[str, Dict[str, Any]]:
    """Renombres demostrados por los DATOS: 'a' (nuestro) es 'b' (referencia) si, en los días que ambos tienen,
    casi todos los valores de b están en a, y ningún otro candidato se le acerca. El parecido del nombre no basta
    (ej. 'Alto Peñas' y 'Salo_M' son estaciones distintas). o_pts/c_pts: Series de (periodo, valor)."""
    only_o = [v for v in only_o if v not in EMPTY_MARKERS]
    if not only_o or not only_c or len(only_o) * len(only_c) > SUGGEST_MAX_PAIRS * 5:
        return {}
    so = {a: set(g.dropna()) for a, g in o_pts.groupby(o_dim) if a in set(only_o)}
    sc = {b: set(g.dropna()) for b, g in c_pts.groupby(c_dim) if b in set(only_c)}
    days = {a: {p[0] for p in s} for a, s in so.items()}
    cand = []
    for b, sb in sc.items():
        scores = []
        for a, sa in so.items():
            shared = {p for p in sb if p[0] in days[a]}
            if len(shared) >= 8:
                scores.append((len(shared & sa) / len(shared), len(shared), a))
        scores.sort(reverse=True)
        # Dos registros pueden traer valores idénticos (empate): decide el que se llama igual salvo mayúsculas/acentos
        same = [x for x in scores if x[0] >= 0.8 and _plain(x[2]) == _plain(b)]
        if len(same) == 1:
            cand.append((*same[0], b))
        elif scores and scores[0][0] >= 0.8 and (len(scores) == 1 or scores[1][0] <= 0.6 * scores[0][0]):
            cand.append((*scores[0], b))
    out: Dict[str, Dict[str, Any]] = {}
    used = set()
    for score, n, a, b in sorted(cand, reverse=True):
        if a not in out and b not in used:
            out[a] = {"to": b, "score": round(score, 2), "evidence": n}
            used.add(b)
    return out


def _is_orden(k: str) -> bool:
    return k.startswith("orden") or k.startswith("order ")


def _orden_target(k: str) -> str:
    return re.sub(r"^(orden|order)\s*", "", k)


def compare_with_client(ours: pd.DataFrame, client: pd.DataFrame, max_examples: int = 15,
                        reference: str = "cliente", sample: bool = False) -> Dict[str, Any]:
    """reference='cliente' (CSV que recibe el cliente: manda también el formato) o 'db_data_core'
    (sus valores coinciden con el cliente, pero su formato no es fiable: se ignoran columnas de tiempo y formato)."""
    fmt_ref = reference == "cliente"
    ours_in, client_in = ours, client
    ours = ours.copy()
    client = client.copy()
    ours.columns = [str(c) for c in ours.columns]
    client.columns = [str(c).strip() for c in client.columns]
    res: Dict[str, Any] = {"rows": {"ours": int(len(ours)), "client": int(len(client))}, "reference": reference}

    # 1. Columnas (por nombre visible, sin acentos ni mayúsculas)
    o_by = {_plain(c): c for c in ours.columns}
    c_by = {_plain(c): c for c in client.columns}
    skip = (lambda k: False) if fmt_ref else (lambda k: k in TIME_NAMES or _is_orden(k))
    res["columns"] = {
        "ours": list(ours.columns), "client": list(client.columns),
        "missing": [c_by[k] for k in c_by if k not in o_by and not skip(k)],
        "extra": [o_by[k] for k in o_by if k not in c_by and not skip(k)],
        "same_order": [_plain(c) for c in ours.columns if _plain(c) in c_by] == [_plain(c) for c in client.columns if _plain(c) in o_by],
    }

    # 2. Tiempo
    oy, om = _period_cols(ours)
    cy, cm = _period_cols(client)
    # Sin Año/Mes: periodo desde Fecha o tiempo (referencia de DB_DATA_CORE o tabla del producto en SQLite)
    def _from_date(df, by):
        f = by.get("fecha") or by.get("tiempo")
        if f is None:
            return None, None
        t = pd.to_datetime(df[f], errors="coerce")
        df["__anio"], df["__mes"] = t.dt.year.astype("Int64").astype(str), t.dt.month.astype("Int64").astype(str)
        return "__anio", "__mes"
    if cy is None:
        cy, cm = _from_date(client, c_by)
    if oy is None:
        oy, om = _from_date(ours, o_by)
    time_info: Dict[str, Any] = {}
    if cm is not None:
        month_vals = client[cm].astype(str).str.strip()
        time_info["client_month"] = "nombre" if month_vals.str.match(r"^[A-Za-zÁÉÍÓÚáéíóúñÑ]").mean() > 0.5 else "número"
    if om is not None:
        month_vals = ours[om].astype(str).str.strip()
        time_info["our_month"] = "nombre" if month_vals.str.match(r"^[A-Za-zÁÉÍÓÚáéíóúñÑ]").mean() > 0.5 else "número"
    time_info["client_has_tiempo"] = any(k in c_by for k in ("tiempo", "fecha"))
    time_info["our_has_tiempo"] = any(k in o_by for k in ("tiempo", "fecha"))
    res["time"] = time_info

    # Claves de periodo comparables
    def _period(df, y, m):
        if y is None:
            return None
        yy = pd.to_numeric(df[y], errors="coerce")
        mm = map_unique(df[m], _month_number) if m is not None else 12
        return (yy * 100 + pd.to_numeric(mm, errors="coerce")).astype("Int64")

    op, cp = _period(ours, oy, om), _period(client, cy, cm)

    # Clave diaria para cruzar montos cuando ambos tienen el día (Día o Fecha): por mes se mezclarían los días
    def _day(df, by):
        if "dia" in by:
            return pd.to_numeric(df[by["dia"]], errors="coerce")
        f = by.get("fecha")
        if f is not None:
            return pd.to_datetime(df[f], errors="coerce").dt.day
        return None
    od, cd = _day(ours, o_by), _day(client, c_by)
    if op is not None and cp is not None and od is not None and cd is not None:
        op_j, cp_j = (op * 100 + od).astype("Int64"), (cp * 100 + cd).astype("Int64")
    else:
        op_j, cp_j = op, cp

    # 3. Periodos
    if op is not None and cp is not None:
        so, sc = {int(x) for x in op.dropna()}, {int(x) for x in cp.dropna()}
        fmt = lambda p: f"{MONTHS_ES[p % 100 - 1][:3].lower()}-{p // 100}" if 1 <= p % 100 <= 12 else str(p)
        only_o, only_c = sorted(so - sc), sorted(sc - so)
        res["periods"] = {
            "ours": [fmt(min(so)), fmt(max(so))] if so else None,
            "client": [fmt(min(sc)), fmt(max(sc))] if sc else None,
            "only_ours": len(only_o), "only_client": len(only_c),
            "before_client": sum(1 for x in only_o if sc and x < min(sc)),
            "after_client": sum(1 for x in only_o if sc and x > max(sc)),
            "only_ours_examples": [fmt(p) for p in only_o[:6]] + (["…"] if len(only_o) > 12 else []) + [fmt(p) for p in only_o[-6:]] if len(only_o) > 12 else [fmt(p) for p in only_o],
            "only_client_examples": [fmt(p) for p in only_c[:12]],
            # Periodos con un solo mes por año en el cliente (ej. solo diciembre antes de cierta fecha)
            "client_annual_years": sorted({p // 100 for p in sc if sum(1 for q in sc if q // 100 == p // 100) == 1}),
            # años en que el cliente tiene un solo periodo y nosotros más de uno
            "annual_to_fix": sorted({p // 100 for p in sc if sum(1 for q in sc if q // 100 == p // 100) == 1
                                     and sum(1 for q in so if q // 100 == p // 100) > 1}),
        }

    # 4. Dimensiones de texto comunes
    common = [k for k in c_by if k in o_by and k not in TIME_NAMES and not _is_orden(k)]
    dims, facts = [], []
    for k in common:
        (facts if _is_numeric_col(client[c_by[k]]) else dims).append(k)
    o_pts = c_pts = None
    if sample and facts and op_j is not None and cp_j is not None:
        fk = facts[0]
        o_val, c_val = pd.to_numeric(ours[o_by[fk]], errors="coerce").round(4), _to_num(client[c_by[fk]]).round(4)
        pts = lambda per, val: pd.Series([(int(p), v) if pd.notna(p) and pd.notna(v) else None
                                          for p, v in zip(per, val)], index=val.index, dtype=object)
        o_pts, c_pts = pts(op_j, o_val), pts(cp_j, c_val)
    dim_info = []
    for k in dims:
        oc, cc = o_by[k], c_by[k]
        ov = map_unique(ours[oc], lambda v: None if v is None or (isinstance(v, float) and pd.isna(v)) else str(v).strip())
        cv = client[cc].astype(str).str.strip()
        o_set = set(ov.dropna()) - {""}
        c_set = set(cv) - EMPTY_MARKERS
        only_o = sorted(o_set - c_set)
        only_c = sorted(c_set - o_set)
        client_empty = sorted(set(cv) & EMPTY_MARKERS)
        our_nulls = int(ov.isna().sum() + (ov == "").sum())
        dim_info.append({
            "column": cc,
            "only_ours": only_o[:max_examples], "only_client": only_c[:max_examples],
            # Con una muestra se exige la prueba de los valores: por parecido saldrían renombres falsos
            "suggested_map": (_map_by_values(ov, cv, o_pts, c_pts, only_o, only_c) if o_pts is not None
                              else _suggest_map(only_o, only_c)),
            "suggest_skipped": len(only_o) * len(only_c) > SUGGEST_MAX_PAIRS,
            "only_ours_count": len(only_o), "only_client_count": len(only_c),
            "client_empty_marker": client_empty[0] if client_empty else None,
            "our_nulls": our_nulls,
            "equal": not only_o and not only_c,
        })
    res["dimensions"] = dim_info

    # 5. Columnas 'orden ...' del cliente: qué número recibe cada valor de su dimensión
    orden_info = []
    for k, cc in c_by.items():
        if not _is_orden(k):
            continue
        target = _orden_target(k)
        dim = c_by.get(target)
        mapping = {}
        if dim is not None:
            pairs = client[[dim, cc]].drop_duplicates()
            mapping = {str(r[dim]): str(r[cc]) for _, r in pairs.iterrows()}
        orden_info.append({"column": cc, "dimension": dim, "values": mapping, "in_ours": k in o_by})
    res["orden"] = orden_info

    # 6. Hechos: cruzar por periodo + dimensiones (aplicando el mapa sugerido y el marcador de vacío)
    fact_info = []
    if facts and op is not None and cp is not None:
        o_keys = pd.DataFrame({"_p": op_j})
        c_keys = pd.DataFrame({"_p": cp_j})
        for d in dim_info:
            k = _plain(d["column"])
            m = {a: v["to"] for a, v in d["suggested_map"].items()}
            marker = d["client_empty_marker"] or "."
            o_keys[k] = map_unique(ours[o_by[k]], lambda v, m=m, marker=marker: marker if v is None or (isinstance(v, float) and pd.isna(v)) or str(v).strip() == "" else m.get(str(v).strip(), str(v).strip()))
            c_keys[k] = client[c_by[k]].astype(str).str.strip()
        keys = list(o_keys.columns)
        for k in facts:
            o_keys["_o_" + k] = pd.to_numeric(ours[o_by[k]], errors="coerce")
            c_keys["_c_" + k] = _to_num(client[c_by[k]])
        o_agg = o_keys.groupby(keys, dropna=False).first().reset_index()
        c_agg = c_keys.groupby(keys, dropna=False).first().reset_index()
        merged = o_agg.merge(c_agg, on=keys, how="outer", indicator=True)
        both = merged[merged["_merge"] == "both"]
        res["join"] = {"both": int(len(both)), "only_ours": int((merged["_merge"] == "left_only").sum()),
                       "only_client": int((merged["_merge"] == "right_only").sum())}
        for k in facts:
            a, b = both["_o_" + k], both["_c_" + k]
            valid = a.notna() & b.notna()
            eq = (a - b).abs() <= (b.abs() * 1e-6).clip(lower=0.01)
            ratio = (b[valid] / a[valid]).replace([float("inf"), -float("inf")], pd.NA).dropna()
            fact_info.append({
                "column": c_by[k], "compared": int(valid.sum()), "equal": int((eq & valid).sum()),
                "client_empty": int(b.isna().sum()),
                "typical_ratio": round(float(ratio.median()), 6) if not ratio.empty else None,
            })
    res["facts"] = fact_info

    # Resumen corto en palabras
    tips: List[str] = []
    who = "del cliente" if fmt_ref else "de DB_DATA_CORE"
    ref_name = "cliente" if fmt_ref else "DB_DATA_CORE"
    if res["columns"]["missing"]:
        tips.append(f"Faltan columnas {who}: " + ", ".join(res["columns"]["missing"]) + ".")
    if res["columns"]["extra"]:
        tips.append(f"Sobran columnas que no están en {ref_name}: " + ", ".join(res["columns"]["extra"]) + ".")
    if fmt_ref and time_info.get("client_month") and time_info.get("our_month") and time_info["client_month"] != time_info["our_month"]:
        tips.append(f"El cliente recibe el mes como {time_info['client_month']}; nosotros como {time_info['our_month']}.")
    for d in dim_info:
        if d["suggested_map"]:
            tips.append(f"{d['column']}: renombrar valores (T9) " + "; ".join(f"'{a}' -> '{v['to']}'" for a, v in d["suggested_map"].items()) + ".")
        if d.get("suggest_skipped"):
            tips.append(f"{d['column']}: {d['only_ours_count']} valores nuestros y {d['only_client_count']} de {ref_name} no coinciden; "
                        f"son demasiados para sugerir renombres automáticos (revisa si la columna está bien mapeada).")
        if d["client_empty_marker"] is not None and d["our_nulls"]:
            tips.append(f"{d['column']}: {ref_name} usa '{d['client_empty_marker']}' donde nosotros dejamos vacío.")
    p = res.get("periods")
    if p and (p["only_ours"] or p["only_client"]):
        tips.append(f"Periodos: nosotros {p['ours'][0]} a {p['ours'][1]}, {ref_name} {p['client'][0]} a {p['client'][1]} "
                    f"({p['only_ours']} solo nuestros, {p['only_client']} solo {who}).")
    for f in fact_info:
        if f["compared"] and f["equal"] < f["compared"]:
            tips.append(f"{f['column']}: {f['equal']} de {f['compared']} montos iguales (cociente típico {f['typical_ratio']}).")
    res["summary"] = tips
    if fmt_ref:
        res["identity"] = identity_check(ours_in, client_in, sample=sample)
    return res


def _cell(v: Any) -> str:
    """Valor de celda como texto, como quedaría en el CSV (None/NaN -> '', 12.0 -> '12')."""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def identity_check(ours: pd.DataFrame, client: pd.DataFrame, max_diffs: int = 60, sample: bool = False) -> Dict[str, Any]:
    """¿Nuestra salida es IDÉNTICA a la muestra de Analyze? (requisito para unir la data nueva con la antigua).

    Celda por celda, dentro del rango de periodos de la muestra:
    - encabezados: mismos nombres exactos y mismo orden;
    - filas: cada fila de la muestra existe en la nuestra y viceversa (clave = periodo + todas las columnas de texto);
    - texto (dimensiones, orden, Año/Mes/Día): idéntico, con mayúsculas, acentos y ceros;
    - montos: el mismo número (tolerancia 1e-9 relativa, solo para la precisión del float).
    Los periodos POSTERIORES a la muestra son data nueva: se informan pero no cuentan como diferencia.
    sample=True: la referencia es solo una MUESTRA del producto final (ej. tabla de la base SQLite): cada fila de la
    muestra debe existir en la nuestra, pero nuestras filas de más no son diferencia."""
    o = ours.copy()
    c = client.copy()
    o.columns = [str(x) for x in o.columns]
    c.columns = [str(x) for x in c.columns]
    checks: List[Dict[str, Any]] = []
    diffs: List[Dict[str, Any]] = []

    def add(cid, label, ok, detail="", group="estructura"):
        # estructura = lo que define la tabla y el CSV (columnas, filas, texto); datos = montos de la fuente
        checks.append({"id": cid, "label": label, "ok": bool(ok), "detail": detail, "group": group})

    # 1. Encabezados exactos y en orden
    oh, ch = list(o.columns), list(c.columns)
    if oh == ch:
        add("headers", "Encabezados idénticos y en el mismo orden", True, " ; ".join(ch))
    else:
        pos = [f"col {i + 1}: nuestra '{a}' / Analyze '{b}'" for i, (a, b) in enumerate(zip(oh, ch)) if a != b]
        if len(oh) != len(ch):
            pos.append(f"{len(oh)} columnas nuestras vs {len(ch)} en Analyze")
        add("headers", "Encabezados idénticos y en el mismo orden", False, "; ".join(pos[:8]))

    # Columnas comparables: las de la muestra que también tenemos (por nombre exacto)
    shared = [x for x in ch if x in o.columns]
    o_by = {_plain(x): x for x in o.columns}
    c_by = {_plain(x): x for x in c.columns}
    y_o, y_c = (o_by.get("ano") or o_by.get("anio")), (c_by.get("ano") or c_by.get("anio"))
    m_o, m_c = o_by.get("mes"), c_by.get("mes")
    d_o, d_c = o_by.get("dia"), c_by.get("dia")
    f_o, f_c = o_by.get("fecha") or o_by.get("tiempo"), c_by.get("fecha") or c_by.get("tiempo")

    def period(df, y, m, d, f):
        if y is not None:
            yy = pd.to_numeric(map_unique(df[y], _cell), errors="coerce")
            mm = pd.to_numeric(map_unique(df[m], _month_number), errors="coerce") if m is not None else pd.Series(12, index=df.index)
            dd = pd.to_numeric(map_unique(df[d], _cell), errors="coerce") if d is not None else pd.Series(0, index=df.index)
            return (yy * 10000 + mm * 100 + dd).astype("Int64")
        if f is not None:
            t = pd.to_datetime(map_unique(df[f], _cell), errors="coerce")
            return (t.dt.year * 10000 + t.dt.month * 100 + (t.dt.day if d is not None else 0)).astype("Int64")
        return None

    po, pc = period(o, y_o, m_o, d_o, f_o), period(c, y_c, m_c, d_c, f_c)
    if pc is None or po is None:
        add("periods", "Periodos comparables", False, "No se encontró Año/Mes/Día ni Fecha en ambas tablas.")
        return {"identical": False, "checks": checks, "diffs": diffs, "new_periods": 0, "compared_rows": 0}

    time_cols = {x for x in (y_c, m_c, d_c, f_c) if x is not None}
    fact_cols = [x for x in shared if x not in time_cols and not _is_orden(_plain(x)) and _is_numeric_col(c[x])]
    text_cols = [x for x in shared if x not in time_cols and x not in fact_cols]

    def fmt_p(p):
        p = int(p)
        y, m, d = p // 10000, (p // 100) % 100, p % 100
        s = f"{y}"
        if 1 <= m <= 12 and (m_c is not None or f_c is not None):
            s += f"-{MONTHS_ES[m - 1]}"
        if d:
            s += f"-{d:02d}"
        return s

    cmin, cmax = int(pc.min()), int(pc.max())
    new_mask = po > cmax
    new_periods = int(po[new_mask].nunique())
    o_in = o[~new_mask.fillna(False)].copy()
    po_in = po[~new_mask.fillna(False)]

    # Clave de fila: periodo + columnas de texto (valor exacto)
    def keyed(df, p):
        k = pd.DataFrame({"_p": p.values}, index=df.index)
        for x in text_cols:
            k[x] = map_unique(df[x], _cell).values
        return k

    ko, kc = keyed(o_in, po_in), keyed(c, pc)
    keys = list(ko.columns)
    dup_o, dup_c = int(ko.duplicated(keys).sum()), int(kc.duplicated(keys).sum())
    add("duplicates", "Sin filas repetidas (misma fecha y mismas dimensiones)", dup_o == 0 and dup_c == 0,
        f"repetidas: {dup_o} nuestras, {dup_c} en Analyze" if (dup_o or dup_c) else "")

    for x in fact_cols + [t for t in time_cols if t in o.columns]:
        ko["_o_" + x] = map_unique(o_in[x], _cell).values
        kc["_c_" + x] = map_unique(c[x], _cell).values
    mo = ko.drop_duplicates(keys)
    mc = kc.drop_duplicates(keys)
    merged = mo.merge(mc, on=keys, how="outer", indicator=True)

    def row_label(r):
        return " | ".join([fmt_p(r["_p"])] + [str(r[x]) for x in text_cols])

    only_o = merged[merged["_merge"] == "left_only"]
    only_c = merged[merged["_merge"] == "right_only"]
    before = int((only_o["_p"] < cmin).sum())
    # Filas que Analyze trae VACÍAS (sin ningún monto): suele ser la grilla completa periodo x dimensiones
    c_fact = ["_c_" + x for x in fact_cols]
    only_c_empty = int(only_c[c_fact].apply(lambda col: col.isin(EMPTY_MARKERS)).all(axis=1).sum()) if c_fact else 0
    if sample:
        add("rows", "Todas las filas de la muestra existen en nuestro producto", only_c.empty,
            f"{len(only_c)} filas de la muestra que no tenemos" if not only_c.empty
            else f"{len(mc)} filas de la muestra encontradas ({len(only_o)} nuestras más, fuera de la muestra: no cuentan)")
    else:
        add("rows", "Mismas filas en el rango de la muestra", only_o.empty and only_c.empty,
            f"{len(only_c)} filas de Analyze que no tenemos; {len(only_o)} nuestras que Analyze no tiene"
            + (f" ({before} anteriores a {fmt_p(cmin)})" if before else ""))
    for _, r in only_c.head(max_diffs // 3).iterrows():
        diffs.append({"row": row_label(r), "column": "(fila)", "ours": "— no existe —", "client": "existe"})
    if not sample:
        for _, r in only_o.head(max_diffs // 3).iterrows():
            diffs.append({"row": row_label(r), "column": "(fila)", "ours": "existe", "client": "— no existe —"})

    both = merged[merged["_merge"] == "both"]

    # Texto de Año/Mes/Día idéntico (ej. 'Enero' vs '1', '01' vs '1')
    t_bad = 0
    for x in [t for t in time_cols if t in o.columns]:
        bad = both[both["_o_" + x] != both["_c_" + x]]
        t_bad += len(bad)
        for _, r in bad.head(5).iterrows():
            diffs.append({"row": row_label(r), "column": x, "ours": r["_o_" + x], "client": r["_c_" + x]})
    add("time_text", "Año / Mes / Día escritos igual", t_bad == 0, f"{t_bad} celdas distintas" if t_bad else "")

    # Montos
    for x in fact_cols:
        a = pd.to_numeric(both["_o_" + x].where(~both["_o_" + x].isin(EMPTY_MARKERS)), errors="coerce")
        b = _to_num(both["_c_" + x])
        same = (a.isna() & b.isna()) | ((a - b).abs() <= (b.abs() * 1e-9).clip(lower=1e-9))
        bad = both[~same]
        if both.empty:
            add(f"fact_{x}", f"Montos de '{x}' idénticos", False, "Sin filas en común: primero hay que igualar las filas.", "datos")
            continue
        add(f"fact_{x}", f"Montos de '{x}' idénticos", bad.empty,
            f"{len(bad)} de {len(both)} distintos" if not bad.empty else f"{len(both)} iguales", "datos")
        for _, r in bad.head(10).iterrows():
            diffs.append({"row": row_label(r), "column": x, "ours": r["_o_" + x] or "(vacío)", "client": r["_c_" + x] or "(vacío)"})
    for x in [x for x in ch if x not in o.columns]:
        add(f"missing_{x}", f"Columna '{x}'", False, "No existe en nuestra salida.")

    identical = all(ch_["ok"] for ch_ in checks)
    return {
        "identical": identical,
        # La estructura es lo que arma el producto; los montos vienen de la data de origen
        "structure_identical": all(ch_["ok"] for ch_ in checks if ch_["group"] == "estructura"),
        "data_identical": all(ch_["ok"] for ch_ in checks if ch_["group"] == "datos"),
        "checks": checks,
        "diffs": diffs[:max_diffs],
        "compared_rows": int(len(both)),
        "client_range": [fmt_p(cmin), fmt_p(cmax)],
        "new_periods": new_periods,
        "only_client_rows": int(len(only_c)),
        "only_client_empty_rows": only_c_empty,
        "only_ours_rows": int(len(only_o)),
        "fact_columns": fact_cols,
        "fact_diffs": {x: next((int(ch_["detail"].split()[0]) for ch_ in checks
                                if ch_["id"] == f"fact_{x}" and not ch_["ok"] and ch_["detail"][:1].isdigit()), 0)
                       for x in fact_cols},
    }


def build_corrections(res: Dict[str, Any], header_to_col: Dict[str, str], time_col: str = "tiempo") -> Dict[str, Any]:
    fmt_ref = res.get("reference", "cliente") == "cliente"
    ref_name = "el cliente" if fmt_ref else "DB_DATA_CORE"
    """Traduce las diferencias en correcciones aplicables.

    - rules: líneas de transform_report (mismo formato que clean_rules/filter_rules), cada una con su motivo;
    - csv_options: formato del csv_sql (mes con nombre, columna Tiempo, orden, orden de columnas);
    - pending: lo que no se puede corregir aquí (ej. hechos que faltan).
    """
    h2c = {_plain(h): c for h, c in header_to_col.items()}
    rules: List[Dict[str, Any]] = []
    for d in res.get("dimensions", []):
        col = h2c.get(_plain(d["column"]))
        if not col:
            continue
        if d["suggested_map"]:
            mapping = {a: v["to"] for a, v in d["suggested_map"].items()}
            rules.append({"id": f"map_{col}", "kind": "clean",
                          "label": f"{d['column']}: renombrar " + "; ".join(f"'{a}' → '{b}'" for a, b in mapping.items()),
                          "code": f"dataframe['{col}'] = dataframe['{col}'].replace({mapping!r})"})
        if d["client_empty_marker"] is not None and d["our_nulls"]:
            m = d["client_empty_marker"]
            rules.append({"id": f"empty_{col}", "kind": "clean",
                          "label": f"{d['column']}: usar '{m}' cuando no hay valor (como {ref_name})",
                          "code": f"dataframe['{col}'] = dataframe['{col}'].fillna({m!r}).replace('', {m!r})"})

    p = res.get("periods") or {}
    first = None
    if p.get("client") and p.get("before_client"):
        # Primer periodo del cliente -> fecha de inicio del producto
        mon, year = p["client"][0].split("-")
        mnum = next((i + 1 for i, m in enumerate(MONTHS_ES) if m[:3].lower() == mon), 1)
        first = f"{int(year):04d}-{mnum:02d}-01"
        rules.append({"id": "start_date", "kind": "filter",
                      "label": f"Empezar en {p['client'][0]} como {ref_name} (quita {p['before_client']} periodos anteriores)",
                      "code": f"dataframe = dataframe[pd.to_datetime(dataframe['{time_col}']) >= '{first}']"})
    annual = [y for y in p.get("annual_to_fix", []) if not first or y >= int(first[:4])]
    if annual:
        rules.append({"id": "annual_years", "kind": "filter",
                      "label": f"Años con solo diciembre en {ref_name}: {', '.join(map(str, annual))}",
                      "code": (f"dataframe = dataframe[~(pd.to_datetime(dataframe['{time_col}']).dt.year.isin({annual!r}) "
                               f"& (pd.to_datetime(dataframe['{time_col}']).dt.month != 12))]")})

    t = res.get("time") or {}
    cols = res.get("columns", {})
    format_ok = (not cols.get("extra") and cols.get("same_order")
                 and t.get("client_month") == t.get("our_month")
                 and all(o.get("in_ours") for o in res.get("orden", [])))
    options: Optional[Dict[str, Any]] = {
        "month_names": t.get("client_month") == "nombre",
        "include_tiempo": bool(t.get("client_has_tiempo")),
        "column_order": res.get("columns", {}).get("client", []),
    }
    # Columnas 'orden <dim>': en Analyze son datos guardados (ej. 8 y 9), así que van como columna REAL del
    # producto (orden_<dim>), no calculadas en el CSV: la unión con la data antigua necesita la misma tabla.
    add_columns: List[Dict[str, str]] = []
    aliases: Dict[str, str] = {}
    for o in res.get("orden", []):
        col = h2c.get(_plain(o["dimension"] or ""))
        if not col or not o["values"] or o.get("in_ours"):
            continue
        vals = {}
        for k, v in o["values"].items():
            try:
                vals[k] = int(float(v))
            except ValueError:
                continue
        if not vals:
            continue
        ocol = f"orden_{col}"
        # Se calcula sobre el valor ya renombrado (las reglas T9 van antes en la lista)
        rules.append({"id": f"orden_{col}", "kind": "clean",
                      "label": f"Nueva columna {ocol} ('{o['column']}'): " + ", ".join(f"{k} = {v}" for k, v in vals.items()),
                      "code": f"dataframe['{ocol}'] = dataframe['{col}'].map({vals!r}).astype('Int64')",
                      "add_column": {"name": ocol, "type": "integer"}})
        add_columns.append({"name": ocol, "type": "integer"})
        aliases[ocol] = o["column"]
    # Grilla completa: Analyze trae filas sin monto para combinaciones que aún no tenían datos
    idn = res.get("identity") or {}
    n_empty = idn.get("only_client_empty_rows") or 0
    if n_empty and n_empty == idn.get("only_client_rows") and not idn.get("only_ours_rows"):
        facts_p = [h2c[_plain(h)] for h in idn.get("fact_columns", []) if _plain(h) in h2c]
        if facts_p:
            rules.append({"id": "fill_grid", "kind": "clean",
                          "label": f"Completar la grilla como Analyze: {n_empty} filas con todas las combinaciones "
                                   f"periodo x dimensiones, con montos vacíos donde no hay dato",
                          "code": (f"_f = {facts_p!r}; _k = [c for c in dataframe.columns if c not in _f and c != '{time_col}']; "
                                   f"dataframe = dataframe[_k].drop_duplicates().merge(dataframe[['{time_col}']].drop_duplicates(), how='cross')"
                                   f".merge(dataframe, on=_k + ['{time_col}'], how='left')")})
    if format_ok or not fmt_ref:
        # Formato ya igual, o la referencia es DB_DATA_CORE (no define formato): queda el estándar del cliente
        options = None

    pending = []
    for h in res.get("columns", {}).get("missing", []):
        if _is_orden(_plain(h)) or _plain(h) in TIME_NAMES:
            continue
        pending.append(f"Falta la columna '{h}': no sale de las columnas actuales (¿hecho calculado, tipo de cambio, catálogo?).")
    for h, n in (idn.get("fact_diffs") or {}).items():
        if n:
            pending.append(f"'{h}': {n} montos distintos a Analyze en el mismo periodo. No es formato: la data de origen "
                           f"(V2) trae otro valor (revisión o más precisión). Para la unión, en esos periodos manda la data "
                           f"antigua; revisa el detalle de diferencias.")
    return {"rules": rules, "csv_options": options, "add_columns": add_columns, "aliases": aliases, "pending": pending}


def detect_currency_columns(client: pd.DataFrame, missing: List[str], header_to_col: Dict[str, str],
                            fx: Optional[pd.Series], frequency: str = "mensual") -> List[Dict[str, Any]]:
    """Columnas de la muestra que faltan y son otra columna convertida con el TC del BCB (ej. Base US$ = Base Bs ÷ TC
    del último día del mes). Se verifica fila por fila; solo se propone si coincide en >= 90% de las filas con TC."""
    from core.published_compare import period_rate_dates
    if fx is None or not missing:
        return []
    y, m = _period_cols(client)
    if y is None:
        return []
    c_by = {_plain(c): c for c in client.columns}
    yy = pd.to_numeric(client[y], errors="coerce")
    mm = pd.to_numeric(map_unique(client[m], _month_number), errors="coerce") if m is not None else pd.Series(12, index=client.index)
    dd = pd.to_numeric(client[c_by["dia"]], errors="coerce") if "dia" in c_by else pd.Series(1, index=client.index)
    dates = pd.to_datetime(pd.DataFrame({"year": yy, "month": mm, "day": dd}), errors="coerce")
    rate = period_rate_dates(dates, "diario" if "dia" in c_by else frequency).map(fx)
    h2c = {_plain(h): c for h, c in header_to_col.items()}
    out = []
    for h in missing:
        k = _plain(h)
        if k in TIME_NAMES or _is_orden(k) or h not in client.columns or not _is_numeric_col(client[h]):
            continue
        target = _to_num(client[h])
        for f in client.columns:
            col = h2c.get(_plain(f))
            if f == h or not col or not _is_numeric_col(client[f]):
                continue
            src = _to_num(client[f])
            valid = src.notna() & target.notna() & rate.notna() & (target != 0)
            if valid.sum() < 5:
                continue
            tol = target[valid].abs() * 1e-6
            for cf, ct, conv in (("BOB", "USD", src[valid] / rate[valid]), ("USD", "BOB", src[valid] * rate[valid])):
                share = float(((conv - target[valid]).abs() <= tol).mean())
                if share >= 0.9:
                    out.append({"header": h, "source_header": f, "amount_col": col, "from": cf, "to": ct,
                                "match": round(share, 4), "checked": int(valid.sum()),
                                "without_rate": int((src.notna() & target.notna() & rate.isna()).sum())})
                    break
            if out and out[-1]["header"] == h:
                break
    return out


def _ref_period_key(ref: pd.DataFrame) -> Tuple[Optional[pd.Series], str]:
    """Clave de periodo de la referencia y su grano ('dia' | 'mes' | 'anio')."""
    c_by = {_plain(c): c for c in ref.columns}
    y = c_by.get("ano") or c_by.get("anio")
    f = c_by.get("fecha") or c_by.get("tiempo")
    if y is not None:
        yy = pd.to_numeric(ref[y], errors="coerce")
        if "mes" not in c_by:
            return yy.astype("Int64"), "anio"
        mm = pd.to_numeric(map_unique(ref[c_by["mes"]], _month_number), errors="coerce")
        if "dia" in c_by:
            dd = pd.to_numeric(ref[c_by["dia"]], errors="coerce")
            return (yy * 10000 + mm * 100 + dd).astype("Int64"), "dia"
        return (yy * 100 + mm).astype("Int64"), "mes"
    if f is not None:
        t = pd.to_datetime(ref[f], errors="coerce")
        return (t.dt.year * 10000 + t.dt.month * 100 + t.dt.day).astype("Int64"), "dia"
    return None, ""


def _sample_period_key(dates: pd.Series, grain: str) -> pd.Series:
    t = pd.to_datetime(dates, errors="coerce")
    if grain == "dia":
        return (t.dt.year * 10000 + t.dt.month * 100 + t.dt.day).astype("Int64")
    if grain == "mes":
        return (t.dt.year * 100 + t.dt.month).astype("Int64")
    return t.dt.year.astype("Int64")


def detect_pivot(sample: pd.DataFrame, ref: pd.DataFrame, missing: List[str], header_to_col: Dict[str, str],
                 numeric_cols: List[str], time_col: str = "tiempo", min_share: float = 0.9) -> Optional[Dict[str, Any]]:
    """Columnas de hecho de la referencia que en nuestra tabla son FILAS (una sola columna de hecho + una dimensión
    que dice qué hecho es, ej. Tipo de Operación = Siniestro / Producción).

    Se decide por VALORES, no por nombres: para cada combinación de valores de 1 o 2 dimensiones, la serie del
    hecho por periodo se compara con cada columna faltante de la referencia. Si hay varias filas por periodo
    (ej. cotizaciones del día) se toma la ÚLTIMA cargada.
    Devuelve {dims, fact, columns: {encabezado: {dim: valor}}, match, checked} o None."""
    from itertools import combinations
    if sample is None or sample.empty or time_col not in sample.columns:
        return None
    def _is_target(h):
        return _plain(h) not in TIME_NAMES and not _is_orden(_plain(h)) and _is_numeric_col(ref[h])
    if not [h for h in missing if h in ref.columns and _is_target(h)]:
        return None
    # Todas las columnas de hecho de la referencia: la única columna de hecho nuestra puede haber tomado el
    # nombre de una de ellas (ej. valor -> 'Compra Oficial US$/Bs') y en realidad mezcla las cuatro
    targets = [h for h in ref.columns if _is_target(h)]
    rkey, grain = _ref_period_key(ref)
    if rkey is None:
        return None
    if rkey.duplicated().mean() > 0.05:
        # La referencia tiene varias filas por periodo (otras dimensiones): este pivot simple no aplica
        return None
    ref_series = {}
    for h in targets:
        s = pd.Series(_to_num(ref[h]).values, index=rkey.values)
        s = s[s.index.notna() & s.notna()]
        ref_series[h] = s[~s.index.duplicated()]
    published = {_plain(c) for c in ref.columns}
    in_ref = {c for h, c in header_to_col.items() if _plain(h) in published}
    cand_dims = [c for c in sample.columns if c not in numeric_cols and c not in (time_col, "robot", "id")
                 and c not in in_ref and 1 < sample[c].nunique(dropna=True) <= 30]
    facts = [c for c in numeric_cols if c in sample.columns and not c.startswith("orden_")]
    skey = _sample_period_key(sample[time_col], grain)
    best = None
    for k in (1, 2):
        for dims in combinations(cand_dims, k):
            for f in facts:
                g = sample.assign(__p=skey.values).dropna(subset=["__p"])
                last = g.groupby(list(dims) + ["__p"], sort=False)[f].last()
                combos = last.index.droplevel("__p").unique()
                if len(combos) > 40:
                    continue
                scores = []
                for combo in combos:
                    combo_t = combo if isinstance(combo, tuple) else (combo,)
                    ser = last.xs(combo_t, level=list(range(k)), drop_level=True) if k > 1 else last.xs(combo_t[0], level=0)
                    ser = pd.to_numeric(ser, errors="coerce").dropna()
                    for h, rs in ref_series.items():
                        common = ser.index.intersection(rs.index)
                        if len(common) < 5:
                            continue
                        a, b = ser.loc[common], rs.loc[common]
                        share = float(((a - b).abs() <= (b.abs() * 1e-6).clip(lower=1e-9)).mean())
                        if share >= min_share:
                            scores.append((share, len(common), h, combo_t))
                scores.sort(reverse=True)
                used_h, used_c, cols = set(), set(), {}
                total, checked = 0.0, 0
                for share, n, h, combo_t in scores:
                    if h in used_h or combo_t in used_c:
                        continue
                    used_h.add(h)
                    used_c.add(combo_t)
                    cols[h] = dict(zip(dims, combo_t))
                    total += share * n
                    checked += n
                if len(cols) >= 2 and (best is None or len(cols) > len(best["columns"])):
                    best = {"dims": list(dims), "fact": f, "columns": cols,
                            "match": round(total / max(checked, 1), 4), "checked": checked,
                            "rows_per_period": round(float(g.groupby(list(dims) + ["__p"]).size().mean()), 1)}
        if best and len(best["columns"]) == len(targets):
            break
    return best


def pivot_rule(pv: Dict[str, Any], names: Dict[str, str]) -> str:
    """Código pandas (una línea, para transform_report) del pivot: filas -> columnas de hecho."""
    dims, fact = pv["dims"], pv["fact"]
    mapping = {"|".join(str(v[d]) for d in dims): names[h] for h, v in pv["columns"].items()}
    return (f"_d = {dims!r}; _v = {fact!r}; _p = {mapping!r}; "
            f"_k = [c for c in dataframe.columns if c not in _d + [_v]]; "
            f"_x = dataframe.assign(_col=dataframe[_d].astype(str).agg('|'.join, axis=1)); "
            f"_x = _x[_x['_col'].isin(list(_p))]; "
            f"dataframe = _x.assign(_col=_x['_col'].map(_p)).groupby(_k + ['_col'], dropna=False, sort=False)[_v]"
            f".last().unstack('_col').reindex(columns=list(_p.values())).reset_index()")
