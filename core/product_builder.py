"""Arma el producto a partir de la migración y de la tabla de referencia (el producto a lograr). Solo lectura.

La referencia manda en columnas y nombres. Aquí se deduce qué columna de la migración es cada columna de la
referencia mirando los DATOS (no los nombres nv1, nv2...), y se explica qué falta para que sean idénticos.
"""
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from core.aux_tables import norm_key, snake_name

_TIME = {"fecha", "tiempo", "ano", "anio", "mes", "dia", "trimestre", "semestre", "semana"}
_IGNORED = {"id", "robot", "fecha_creacion", "fecha_modificacion", "observations"}


def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s, errors="coerce")


def _is_num(s: pd.Series) -> bool:
    v = s.dropna().astype(str).str.strip()
    v = v[v != ""]
    return bool(len(v)) and _num(v).notna().mean() > 0.95


def suggest_mapping(raw: pd.DataFrame, ref: pd.DataFrame) -> Dict[str, Any]:
    """{columna de la migración -> nombre de producto} + tipos y encabezados.

    1) fecha -> columna de fecha; 2) valor -> columna numérica que comparte más pares (fecha, valor);
    3) textos: se cruzan las filas cuyo par (fecha, valor) es único en ambos lados y se elige la columna que
       corresponde una a una (así 'Humedad Relativa Media' se reconoce como 'Humedad Relativa Media Diaria').
       Sin cruce posible, se usa la coincidencia directa de valores."""
    notes: List[str] = []
    snake = {c: snake_name(c) for c in ref.columns}
    mapping: Dict[str, str] = {}
    headers: Dict[str, str] = {}
    types: Dict[str, str] = {}

    raw_date = "fecha" if "fecha" in raw.columns else None
    raw_val = "valor" if "valor" in raw.columns else None
    ref_date = next((c for c in ref.columns if snake[c] in ("fecha", "tiempo")), None)
    if raw_date:
        mapping[raw_date], types["tiempo"] = "tiempo", "date"
        if ref_date:
            headers["tiempo"] = str(ref_date)
            notes.append(f"{ref_date!s} ← {raw_date}")
    if not (raw_date and raw_val and ref_date):
        return {"ok": False, "mapping": mapping, "headers": headers, "types": types, "notes": notes,
                "error": "Se necesita fecha y valor en la migración, y una columna Fecha en la referencia."}

    rd = pd.to_datetime(raw[raw_date], errors="coerce").dt.strftime("%Y-%m-%d")
    fd = pd.to_datetime(ref[ref_date], errors="coerce").dt.strftime("%Y-%m-%d")
    raw_pt = pd.Series(list(zip(rd, _num(raw[raw_val]).round(4))), index=raw.index)
    raw_set = set(raw_pt)

    # Hecho
    best: Optional[Tuple[float, Any, pd.Series]] = None
    for c in ref.columns:
        if snake[c] in _TIME or snake[c].startswith("orden") or not _is_num(ref[c]):
            continue
        pt = pd.Series(list(zip(fd, _num(ref[c]).round(4))), index=ref.index)
        ok = _num(ref[c]).notna()
        score = pt[ok].isin(raw_set).mean() if ok.any() else 0
        if best is None or score > best[0]:
            best = (score, c, pt)
    if best is None or best[0] < 0.5:
        return {"ok": False, "mapping": mapping, "headers": headers, "types": types, "notes": notes,
                "error": "Los valores de la migración no aparecen en la referencia en las mismas fechas: "
                         "¿es la tabla correcta para este reporte?"}
    score, fact, ref_pt = best
    mapping[raw_val], headers[snake[fact]], types[snake[fact]] = snake[fact], str(fact), "numeric"
    notes.append(f"{fact!s} ← {raw_val} ({score:.0%} de los valores aparecen en la misma fecha).")

    # Textos
    ru, fu = ~raw_pt.duplicated(keep=False), ~ref_pt.duplicated(keep=False)
    raw_cols = [c for c in raw.columns if c not in _IGNORED | {raw_date, raw_val}
                and not _is_num(raw[c]) and raw[c].nunique() > 1]
    ref_cols = [c for c in ref.columns if c not in (ref_date, fact) and snake[c] not in _TIME
                and not _is_num(ref[c]) and ref[c].nunique() > 1]
    a = raw.loc[ru, raw_cols].map(norm_key) if raw_cols else pd.DataFrame(index=raw.index[ru])
    b = ref.loc[fu, ref_cols].map(norm_key) if ref_cols else pd.DataFrame(index=ref.index[fu])
    a.columns, b.columns = [f"o|{c}" for c in raw_cols], [f"r|{c}" for c in ref_cols]
    both = a.assign(_pt=raw_pt[ru]).merge(b.assign(_pt=ref_pt[fu]), on="_pt")
    scores = []
    for rc in raw_cols:
        ov = set(raw[rc].dropna().map(norm_key))
        for fc in ref_cols:
            fv = set(ref[fc].dropna().map(norm_key)) - {""}
            overlap = len(ov & fv) / max(len(fv), 1)
            purity = 0.0
            if len(both) >= 30 and both[f"o|{rc}"].nunique() > 1:
                ct = both.groupby([f"o|{rc}", f"r|{fc}"]).size()
                purity = min(ct.groupby(level=0).max().sum(), ct.groupby(level=1).max().sum()) / len(both)
            if purity >= 0.9 or (len(both) < 30 and overlap >= 0.5):
                scores.append((purity + overlap, purity, overlap, rc, fc))
    used = set()
    for _s, purity, overlap, rc, fc in sorted(scores, key=lambda x: -x[0]):
        if rc in mapping or fc in used:
            continue
        used.add(fc)
        mapping[rc], headers[snake[fc]], types[snake[fc]] = snake[fc], str(fc), "text"
        notes.append(f"{fc!s} ← {rc} (" + (f"corresponden en {purity:.0%} de {len(both):,} filas cruzadas"
                                          if purity else f"{overlap:.0%} de los valores en común") + ").")
    left = [str(c) for c in ref.columns if c not in used and c not in (ref_date, fact) and snake[c] not in _TIME]
    return {"ok": True, "mapping": mapping, "headers": headers, "types": types, "notes": notes, "unmapped": left}


def explain_differences(ours: pd.DataFrame, ref: pd.DataFrame, attributes: List[str], fact: str) -> Dict[str, Any]:
    """Cruza por las columnas que vienen de la migración y dice en qué atributos de la tabla auxiliar difiere cada
    una: así se sabe qué dato del catálogo hay que revisar."""
    def clean(df):
        df = df.copy()
        df.columns = [str(c).strip() for c in df.columns]
        for c in df.columns:
            df[c] = df[c].map(lambda v: "." if v is None or (isinstance(v, float) and pd.isna(v)) or str(v).strip() in ("", "None", "nan")
                              else str(v).strip())
            if snake_name(c) in ("fecha", "tiempo"):
                df[c] = df[c].str[:10]
        return df
    o, r = clean(ours), clean(ref)
    fact = str(fact).strip()
    attrs = [str(x).strip() for x in attributes if str(x).strip() in o.columns and str(x).strip() in r.columns]
    keys = [c for c in r.columns if c in o.columns and c not in attrs and c != fact]
    if not keys or fact not in o.columns:
        return {}
    j = r.merge(o.drop_duplicates(subset=keys), on=keys, how="left", suffixes=("|r", "|o"), indicator=True)
    found = j["_merge"] == "both"
    same_val = (_num(j[f"{fact}|r"]) - _num(j[f"{fact}|o"])).abs() < 0.005
    bad = pd.Series(False, index=j.index)
    text_keys = [c for c in keys if snake_name(c) not in _TIME]
    # La columna que identifica al registro del catálogo: la de más valores distintos (ej. la estación)
    entity = max(text_keys, key=lambda c: r[c].nunique()) if text_keys else keys[0]
    items: List[Dict[str, Any]] = []
    for c in attrs:
        d = found & (j[f"{c}|r"] != j[f"{c}|o"])
        bad |= d
        for (e, x, y), n in j[d].groupby([entity, f"{c}|o", f"{c}|r"]).size().items():
            items.append({"entity": e, "column": c, "ours": x, "reference": y, "rows": int(n)})
    return {"rows": int(len(j)), "found": int(found.sum()), "values_equal": int((found & same_val).sum()),
            "identical": int((found & same_val & ~bad).sum()), "entity_column": entity,
            "missing_rows": int((~found).sum()), "items": items}
