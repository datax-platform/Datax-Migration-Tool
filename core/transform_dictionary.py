"""Diccionario de Transformaciones (Excel hecho por un externo: NO oficial ni 100% fiable).

Hojas:
    Plan Maestro de Cubos: cubo -> db_code -> rango de reportes -> transformaciones (T1..T16) + observaciones
    T1..T16: definición, requisitos y "DÓNDE SE APLICÓ" (cubo | campo origen | campo destino | detalle)

Se guarda como output/transform_dictionary.json y el sugeridor de nombres lo usa para:
    - nombres confirmados (T1 renombre, T9 diccionario de negocio, T8 normalización)
    - columnas que se eliminan (T10)
    - avisos de transformaciones que el producto tendrá que hacer (T4 moneda, T7 Año/Mes, T12 escala...)
"""

import json
import os
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

import pandas as pd

DICTIONARY_PATH = os.path.join("output", "transform_dictionary.json")
REPORT_CODE_RE = re.compile(r"D_([A-Z]{2})_(\d{9})_(\d{2})")
CUBE_CODE_RE = re.compile(r"\b(S_[A-Z0-9_]+|SPIM_[A-Z0-9_]+)\b")
# Transformaciones que cambian el NOMBRE de una columna (las demás son avisos)
NAMING_TRANSFORMS = {"T1", "T8", "T9"}


def is_transform_workbook(path: str) -> bool:
    try:
        return any("plan maestro" in s.lower() for s in pd.ExcelFile(path).sheet_names)
    except Exception:
        return False


def _txt(v: Any) -> str:
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v).strip()


def expand_report_codes(text_: str) -> List[str]:
    """'D_BO_000000447_01 a 18' -> 447_01..447_18; 'D_BO_000000496_01 / 497_01' -> 496_01, 497_01."""
    text_ = _txt(text_)
    m = REPORT_CODE_RE.search(text_)
    if not m:
        return []
    country, base, first = m.group(1), m.group(2), int(m.group(3))
    rest = text_[m.end():]
    rng = re.match(r"^\s*a\s*(\d{1,2})\b", rest)
    if rng:
        return [f"D_{country}_{base}_{i:02d}" for i in range(first, int(rng.group(1)) + 1)]
    codes = [m.group(0)]
    for other in re.findall(r"/\s*(\d{1,9})_(\d{2})", rest):
        codes.append(f"D_{country}_{int(other[0]):09d}_{other[1]}")
    return codes


def parse_transform_workbook(path: str) -> Dict[str, Any]:
    xl = pd.ExcelFile(path)
    cubes: List[Dict[str, Any]] = []
    transforms: Dict[str, Dict[str, Any]] = {}
    applications: List[Dict[str, str]] = []

    for sheet in xl.sheet_names:
        df = xl.parse(sheet, header=None).dropna(how="all")
        rows = [[_txt(v) for v in r] for _, r in df.iterrows()]
        if "plan maestro" in sheet.lower():
            header = next((r for r in rows if "codigo-cubo" in [c.lower() for c in r]), None)
            if not header:
                continue
            idx = {c.lower(): i for i, c in enumerate(header) if c}
            get = lambda r, k: r[idx[k]] if k in idx and idx[k] < len(r) else ""  # noqa: E731
            for r in rows[rows.index(header) + 1:]:
                reports = expand_report_codes(get(r, "report_code"))
                if not reports:
                    continue
                cubes.append({
                    "fuente": get(r, "fuente"), "cube": get(r, "codigo-cubo"), "name": get(r, "nombre"),
                    "db_code": get(r, "d.b. code"), "reports": reports, "report_name": get(r, "report_name"),
                    "csv_path": get(r, "path csv"), "status": get(r, "estado"),
                    "transforms": [t.strip() for t in get(r, "transformaciones").split(",") if t.strip()],
                    "observations": get(r, "observaciones"),
                })
            continue
        tm = re.match(r"^\s*(T\d{1,2})\s*$", sheet)
        if not tm:
            continue
        code = tm.group(1)
        cells = [[c for c in r if c] for r in rows]
        title = cells[0][0] if cells and cells[0] else code
        info = {"code": code, "title": title, "definition": "", "requirements": []}
        section = ""
        for r in cells[1:]:
            if not r:
                continue
            head = r[0].upper()
            if head in ("DEFINICIÓN", "DEFINICION"):
                section = "def"
                continue
            if head.startswith("REQUISITOS"):
                section = "req"
                continue
            if head.startswith("EJEMPLO VISUAL"):
                section = "ex"
                continue
            if head.startswith("DÓNDE SE APLICÓ") or head.startswith("DONDE SE APLICO"):
                section = "apps"
                continue
            if head.startswith("DETALLE EXTENDIDO"):
                break
            if section == "def" and not info["definition"]:
                info["definition"] = r[0]
            elif section == "req":
                info["requirements"].append(r[0].lstrip("•").strip())
            elif section == "apps":
                if r[0].lower() == "cubo" or len(r) < 3:
                    continue
                applications.append({"t": code, "cube_ref": r[0], "origin": r[1], "dest": r[2],
                                     "detail": r[3] if len(r) > 3 else ""})
        transforms[code] = info
    return {"cubes": cubes, "transforms": transforms, "applications": applications}


def save_dictionary(data: Dict[str, Any], source: str, path: str = DICTIONARY_PATH) -> Dict[str, Any]:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    payload = {"imported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "source": source, **data}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)
    return {"cubes": len(data["cubes"]), "transforms": len(data["transforms"]),
            "applications": len(data["applications"]), "path": path}


def load_dictionary(path: str = DICTIONARY_PATH) -> Dict[str, Any]:
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh) or {}
    except (OSError, ValueError):
        return {}


# ---------------------------------------------------------------------------
# Cruce con un reporte
# ---------------------------------------------------------------------------

def _ident(name: str) -> str:
    clean = str(name or "").strip().lower().translate(str.maketrans("áéíóúñü", "aeiounu"))
    clean = re.sub(r"[^a-z0-9_]", "_", clean)
    return re.sub(r"_+", "_", clean).strip("_")


def _split_top(text_: str, seps: str = ",") -> List[str]:
    """Separa por comas que no estén dentro de paréntesis ni comillas."""
    out, depth, quote, buf = [], 0, "", ""
    for ch in text_:
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif ch in seps and depth == 0:
            out.append(buf.strip())
            buf = ""
            continue
        buf += ch
    if buf.strip():
        out.append(buf.strip())
    return out


def _field_name(part: str) -> str:
    """"nv1 ('Cartera...')" -> 'nv1'; "Cuenta Nv 2 'Ajuste...'" -> 'Cuenta Nv 2'."""
    return re.split(r"[('\"]", part, 1)[0].strip(" .:-")


def expand_columns(part: str) -> List[str]:
    """'titulo1-5' -> titulo1..titulo5; 'titulo1/4/5' -> titulo1, titulo4, titulo5."""
    raw = _field_name(part).lower()
    m = re.match(r"^([a-z_]+?)(\d+)\s*-\s*(\d+)$", raw)
    if m and int(m.group(3)) > int(m.group(2)):
        return [f"{m.group(1)}{i}" for i in range(int(m.group(2)), int(m.group(3)) + 1)]
    m = re.match(r"^([a-z_]+?)(\d+(?:/\d+)+)$", raw)
    if m:
        return [f"{m.group(1)}{n}" for n in m.group(2).split("/")]
    name = _ident(raw)
    return [name] if name else []


def _source_column(origin_part: str, col_ids: Dict[str, str]) -> Optional[str]:
    """Columna de la migración a la que se refiere el origen ('DETALLE '[305]...'' -> detalle)."""
    field = _field_name(origin_part)
    for cand in (_ident(field), _ident(field.split(" ")[0]) if field else ""):
        if cand and cand in col_ids:
            return col_ids[cand]
    return None


def report_dictionary(report_code: str, data: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Cubo del reporte + aplicaciones de T1..T16 que lo mencionan (por código de cubo o por fuente)."""
    data = data if data is not None else load_dictionary()
    if not data:
        return None
    cube = next((c for c in data.get("cubes", []) if report_code in c["reports"]), None)
    if not cube:
        return None
    codes = {cc.strip() for cc in re.split(r"[;,]", cube["cube"]) if cc.strip()}
    fuente = cube["fuente"].lower()
    apps = []
    for a in data.get("applications", []):
        ref = a["cube_ref"]
        ref_codes = set(CUBE_CODE_RE.findall(ref))
        if ref_codes & codes:
            apps.append({**a, "scope": "cubo"})
        elif not ref_codes and fuente and ref.lower().split(" ")[0].strip("(") == fuente \
                and a["t"] in cube["transforms"]:
            apps.append({**a, "scope": "fuente"})  # ej. "APS (varios cubos)", "ADUANA"
        elif not ref_codes and ref.lower().startswith("genérico") and fuente in ref.lower():
            apps.append({**a, "scope": "fuente"})
    transforms = data.get("transforms", {})
    return {
        **cube,
        "transform_info": [{"code": t, "title": transforms.get(t, {}).get("title", t),
                            "definition": transforms.get(t, {}).get("definition", "")}
                           for t in cube["transforms"]],
        "applications": apps,
    }


def column_hints(rd: Dict[str, Any], columns: List[str]) -> Dict[str, Dict[str, Any]]:
    """Por columna de la migración: nombre o exclusión que dice el diccionario."""
    hints: Dict[str, Dict[str, Any]] = {}
    col_ids = {_ident(c): c for c in columns}
    for a in rd.get("applications", []):
        # El diccionario lo hizo un externo: no es oficial ni 100% fiable -> nunca "alta"
        conf = "media" if a["scope"] == "cubo" else "baja"
        where = a["cube_ref"]
        if a["t"] == "T10":
            col_part = a["origin"].split(";", 1)[0]
            if "filas" in col_part.lower().split(",")[0]:
                continue
            for part in _split_top(col_part):
                if part.lower().startswith("filas"):
                    break
                for name in expand_columns(part):
                    if name in col_ids and col_ids[name] not in hints:  # noqa: SIM102
                        hints[col_ids[name]] = {"include": False, "confidence": conf,
                                                "reason": f"Diccionario no oficial T10 ({where}): columna eliminada en el producto."}
            continue
        if a["t"] not in NAMING_TRANSFORMS:
            continue
        origins, dests = _split_top(a["origin"]), _split_top(a["dest"])
        if len(origins) != len(dests):
            continue
        for o, d in zip(origins, dests):
            col = _source_column(o, col_ids)
            dst = _field_name(d)
            if col and dst and col not in hints:
                hints[col] = {"name": _ident(dst), "alias": dst, "confidence": conf,
                              "reason": f"Diccionario no oficial {a['t']} ({where}): {o} -> {d}. {a['detail']}".strip()}
    return hints


def report_notes(rd: Dict[str, Any]) -> List[str]:
    """Avisos de transformaciones que no son de nombre (moneda, fecha, escala, totales...)."""
    notes = []
    for a in rd.get("applications", []):
        if a["t"] in NAMING_TRANSFORMS:
            continue
        notes.append(f"{a['t']}: {a['origin']} -> {a['dest']}" + (f" ({a['detail']})" if a["detail"] else ""))
    if rd.get("observations"):
        notes.append(f"Observación: {rd['observations']}")
    return list(dict.fromkeys(notes))
