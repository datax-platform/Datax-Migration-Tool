"""Especificaciones de diseño de productos (Excel del equipo, ej. hoja APS de producto.xlsx).

Cada bloque del Excel describe un reporte:
    Codigo Spim: SPIM_0204_ERCSP
    Codigo B.D.: DB_BO_000015
    Codigo Tabla: D_BO_000000447_56
    nombre reporte: Estado de Resultados ...
    | file | titulo1 | ... | nv1 | DETALLE | nv2 | fecha | valor |      <- columnas de la tabla de migración
    | ...filas de ejemplo...                                         |
    | excluir | que es ? | ... | cuenta | cia seguro | | monto |    <- qué hacer con cada columna
    notas a la derecha: hechos, datos calculados, tratamiento de glosas

Se convierte a JSON (output/product_specs.json) para que el sugeridor de nombres lo use.
"""

import json
import os
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

import pandas as pd

SPECS_PATH = os.path.join("output", "product_specs.json")
DATA_FILE_RE = re.compile(r"\.(pdf|xlsx?|xlsm|csv|html?|txt)\s*$", re.IGNORECASE)


def _ident(name: str) -> str:
    clean = str(name or "").strip().lower().translate(str.maketrans("áéíóúñü", "aeiounu"))
    clean = re.sub(r"[^a-z0-9_]", "_", clean)
    return re.sub(r"_+", "_", clean).strip("_")


def _cells(row: pd.Series) -> Dict[int, str]:
    return {int(j): str(v).strip() for j, v in row.items() if pd.notna(v) and str(v).strip()}


def parse_spec_workbook(path: str) -> Dict[str, Dict[str, Any]]:
    """Lee todas las hojas con bloques 'Codigo Tabla:' y devuelve {codigo_reporte: especificación}."""
    specs: Dict[str, Dict[str, Any]] = {}
    xl = pd.ExcelFile(path)
    for sheet in xl.sheet_names:
        df = xl.parse(sheet, header=None)
        if df.empty:
            continue
        blocks: List[Dict[str, Any]] = []
        current: Optional[Dict[str, Any]] = None
        for _i, row in df.iterrows():
            cells = _cells(row)
            first = cells.get(min(cells)) if cells else ""
            if re.match(r"^c[oó]digo\s+spim\s*:", first, re.IGNORECASE):
                current = {"meta": {}, "rows": []}
                blocks.append(current)
            if current is not None:
                current["rows"].append(cells)

        for block in blocks:
            meta: Dict[str, str] = {}
            header: Optional[Dict[int, str]] = None
            mapping: Dict[str, str] = {}
            notes: List[str] = []
            examples = 0
            for cells in block["rows"]:
                first_col = min(cells) if cells else None
                first = cells.get(first_col, "") if cells else ""
                if header is None and ":" in first and first_col == 0:
                    key, val = first.split(":", 1)
                    meta[_ident(key)] = val.strip()
                    continue
                if header is None and any(v.lower() == "file" for v in cells.values()):
                    header = {j: v for j, v in cells.items()}
                    continue
                if header is None:
                    continue
                in_header = {j: v for j, v in cells.items() if j in header}
                outside = [v for j, v in cells.items() if j not in header]
                notes.extend(outside)
                if not in_header:
                    continue
                if any(DATA_FILE_RE.search(v) for v in in_header.values()):
                    examples += 1
                    continue
                if not mapping and len(in_header) >= 2:
                    mapping = {header[j]: v for j, v in in_header.items()}
            code = (meta.get("codigo_tabla") or "").strip()
            if not code:
                continue
            if not header:  # bloques solo con metadatos y notas (sin tabla de columnas)
                notes = [c for cells in block["rows"] for j, c in cells.items() if not (j == 0 and ":" in c)]
            entry = {
                "report_code": code,
                "db_code": meta.get("codigo_b_d") or meta.get("codigo_bd") or "",
                "spim_code": meta.get("codigo_spim", ""),
                "report_name": meta.get("nombre_reporte", ""),
                "sheet": sheet,
                "columns": [header[j] for j in sorted(header)] if header else [],
                "mapping": {_ident(k): v for k, v in mapping.items()},
                "mapping_raw": mapping,
                "notes": list(dict.fromkeys(n for n in notes if n)),
                "examples": examples,
            }
            previous = specs.get(code)
            if previous and previous["mapping"] and not entry["mapping"]:
                previous["notes"] = list(dict.fromkeys(previous["notes"] + entry["notes"]))
                continue
            specs[code] = entry
    return specs


def save_specs(specs: Dict[str, Dict[str, Any]], source: str, path: str = SPECS_PATH) -> Dict[str, Any]:
    existing = load_specs(path)
    existing.update(specs)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    payload = {"imported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "source": source, "specs": existing}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)
    return {"imported": len(specs), "total": len(existing), "path": path}


def load_specs(path: str = SPECS_PATH) -> Dict[str, Dict[str, Any]]:
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            return (json.load(fh) or {}).get("specs", {})
    except (OSError, ValueError):
        return {}


def facts_from_notes(notes: List[str]) -> List[str]:
    """'- Monto Bs; Monto US$' -> ['monto_bs', 'monto_us'] (los hechos que pide la especificación)."""
    facts: List[str] = []
    capture = False
    for note in notes or []:
        low = note.lower().strip()
        if low.startswith("hechos"):
            capture = True
            rest = note.split(":", 1)[1] if ":" in note else ""
            if not rest.strip():
                continue
            note = rest
        elif capture and not note.strip().startswith("-"):
            capture = False
        if capture:
            for part in re.split(r"[;,]", note.lstrip("- ")):
                part = part.strip().replace("$", "")
                if part:
                    facts.append(_ident(part.replace("US", "us")))
    return list(dict.fromkeys(f for f in facts if f))


def interpret_spec_value(text_: str) -> Dict[str, Any]:
    """Traduce la instrucción de una celda de la especificación a una sugerencia."""
    t = (text_ or "").strip()
    low = t.lower()
    if not t:
        return {}
    if low in ("excluir", "excluido", "no", "eliminar", "quitar"):
        return {"include": False, "reason": "La especificación dice 'excluir'."}
    if "?" in t:
        return {"open_question": True, "reason": f"La especificación lo deja como pregunta abierta: '{t}'."}
    paren = re.match(r"^(.*?)\s*\(([^)]*)\)\s*$", t)
    if paren and paren.group(1).strip():
        base = interpret_spec_value(paren.group(1))
        base["instruction"] = paren.group(2).strip()
        base["reason"] = base.get("reason", "") + f" Instrucción: '{paren.group(2).strip()}'."
        return base
    if "metrica" in low and ("!" in t or "/" in t):
        return {"include": False,
                "reason": "La especificación indica que de aquí salen metrica y unidad_metrica (lo hace la migración)."}
    parts = [p.strip() for p in re.split(r"\s*!\s*", t) if p.strip()]
    if len(parts) == 2 and all(len(p.split()) <= 3 for p in parts):
        return {"name": _ident(parts[1]), "alias": parts[1][:1].upper() + parts[1][1:],
                "derived": _ident(parts[0]),
                "reason": f"Especificación '{t}': jerarquía {parts[0]} > {parts[1]}; '{_ident(parts[0])}' se deriva en transform_report."}
    if len(t.split()) > 3:
        return {"instruction": t, "reason": f"Instrucción de la especificación: '{t}' (requiere transformación)."}
    return {"name": _ident(t), "alias": t[:1].upper() + t[1:], "reason": f"La especificación la llama '{t}'."}
