"""Perfil genérico de un documento de muestra (PDF o CSV) para la IA y el validador.

- describe_pdf_structure(): texto para la inspección que recibe la IA: tabla con índices de
  columna, columnas que solo traen símbolos (flechas), números partidos por espacios,
  separador decimal real del documento y páginas que repiten la misma tabla con otras entidades.
- document_numbers(): todos los números que trae el documento, para comprobar que los
  valores del robot salen del documento (detecta separador decimal mal aplicado o columnas corridas).
- check_values_against_document(): esa comprobación.
"""

import csv
import math
import re
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

SYMBOL_ONLY_RE = re.compile(r"^[↑↓↗↘▲▼△▽=+\-–—→←•*]+$")
SPLIT_NUMBER_RE = re.compile(r"^-?\d{1,3}(?: \d+)+(?:[.,]\d+)?%?$")  # "1 10.00" = 110.00
DOT_DECIMAL_RE = re.compile(r"(?<![\d.,])-?\d+\.\d{1,4}%?(?![\d.,])")
COMMA_DECIMAL_RE = re.compile(r"(?<![\d.,])-?\d+,\d{1,4}%?(?![\d.,])")
NUMBER_IN_TEXT_RE = re.compile(r"-?\d[\d.,]*")


def _clean(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v)).strip() if v is not None else ""


def _is_numberish(s: str) -> bool:
    s = s.replace(" ", "").rstrip("%")
    return bool(re.fullmatch(r"[-+(]?\d[\d.,]*\)?", s))


def detect_decimal_separator(text: str) -> Optional[str]:
    dots = len(DOT_DECIMAL_RE.findall(text))
    commas = len(COMMA_DECIMAL_RE.findall(text))
    if dots == commas == 0:
        return None
    return "." if dots > commas else ","


def _main_table(page):
    # tabla de datos: al menos 3 filas y 3 columnas (descarta marcos de página y recuadros)
    tables = [t for t in page.find_tables() if len(t.rows) >= 3 and max((len(r.cells) for r in t.rows), default=0) >= 3]
    if not tables:
        return None
    return max(tables, key=lambda t: (t.bbox[2] - t.bbox[0]) * (t.bbox[3] - t.bbox[1]))


def describe_pdf_structure(file_path: str, page_number: int = 1, platform_decimal: str = "") -> List[str]:
    """Líneas de texto que describen la tabla del PDF para la IA."""
    import pdfplumber

    out: List[str] = []
    with pdfplumber.open(file_path) as pdf:
        n_pages = len(pdf.pages)
        idx = page_number - 1 if page_number and 1 <= page_number <= n_pages else 0
        page = pdf.pages[idx]
        table = _main_table(page)
        all_text = "\n".join((p.extract_text() or "") for p in pdf.pages[:30])

        # Páginas que repiten la misma tabla con otras entidades (ciudades, bancos, regiones...)
        page_groups: List[Tuple[int, str, List[str], int]] = []
        for i, p in enumerate(pdf.pages[:30], start=1):
            lines = [l for l in (p.extract_text() or "").splitlines() if l.strip()]
            t = _main_table(p)
            group: List[str] = []
            width = 0
            if t:
                extracted = t.extract() or [[]]
                width = max((len(r) for r in extracted), default=0)
                group = [_clean(c) for c in extracted[0][1:] if c and _clean(c) and not _is_numberish(_clean(c))]
            page_groups.append((i, lines[0] if lines else "", group, width))

        rows = (table.extract() or []) if table is not None else []
        n_cols = max((len(r) for r in rows), default=0)
        if n_cols < 3:
            table = None  # marco de página o recuadro de texto, no una tabla de datos
        if table is not None:
            out.append(f"\n=== TABLA DE LA PÁGINA {idx + 1} (pdfplumber.extract_table, índices de columna 0-based) ===")
            data_start = None
            for r_i, row in enumerate(rows):
                cells = [_clean(c) for c in row]
                if sum(1 for c in cells if c and _is_numberish(c)) >= 2:
                    data_start = r_i
                    break
            header_rows = rows[: data_start if data_start is not None else min(4, len(rows))]
            for r_i, row in enumerate(header_rows):
                desc = " | ".join(f"[{c}] {_clean(v)!r}" for c, v in enumerate(row) if _clean(v))
                out.append(f"  fila encabezado {r_i}: {desc}")
            if data_start is not None:
                shown = 0
                for r_i in range(data_start, len(rows)):
                    row = rows[r_i]
                    desc = " | ".join(f"[{c}] {_clean(v)!r}" for c, v in enumerate(row) if _clean(v))
                    out.append(f"  fila {r_i}: {desc}")
                    shown += 1
                    if shown >= 6:
                        break

            # Diagnóstico de columnas
            data_rows = [r for r in rows[(data_start or 0):] if sum(1 for c in r if c and _is_numberish(_clean(c))) >= 2]
            notes: List[str] = []
            if data_rows:
                symbol_cols = []
                for c in range(n_cols):
                    vals = [_clean(r[c]) for r in data_rows if c < len(r) and _clean(r[c])]
                    if vals and all(SYMBOL_ONLY_RE.match(v) for v in vals):
                        symbol_cols.append((c, sorted(set(vals))[:4]))
                for c, vals in symbol_cols:
                    notes.append(
                        f"La columna [{c}] solo trae símbolos {vals} (flechas/indicadores): NO es un valor; "
                        f"el dato que acompaña está en la columna vecina. Mapea cada columna por su índice real."
                    )
                split_examples = [
                    _clean(v) for r in data_rows[:15] for v in r if v and SPLIT_NUMBER_RE.match(_clean(v))
                ][:3]
                if split_examples:
                    notes.append(
                        f"Los números vienen partidos por espacios dentro de la celda (ej. {split_examples}): "
                        "quita los espacios entre dígitos de CADA celda antes de convertir ('1 10.00' -> '110.00')."
                    )
                textual = Counter(
                    _clean(v).lower() for r in data_rows for v in r
                    if v and _clean(v) and not _is_numberish(_clean(v)) and not SYMBOL_ONLY_RE.match(_clean(v))
                    and len(_clean(v)) <= 8
                )
                no_data = [t for t, n in textual.items() if n >= 3 and re.fullmatch(r"[a-z./\-]+", t)]
                if no_data:
                    notes.append(f"Marcas de 'sin dato' en celdas numéricas: {no_data[:4]} -> trátalas como vacío (no generes fila).")
            if notes:
                out.append("  OBSERVACIONES DE LA TABLA:")
                out.extend(f"   - {n}" for n in notes)

        dec = detect_decimal_separator(all_text)
        if dec:
            msg = f"\nSeparador decimal que usa el documento: '{dec}'"
            if platform_decimal and platform_decimal != dec:
                msg += (
                    f" (el parámetro decimal_separator de la plataforma dice '{platform_decimal}'). "
                    f"Para convertir los números de ESTE documento usa '{dec}'; si no, los valores salen "
                    "multiplicados (110.00 -> 11000)."
                )
            out.append(msg)

        # Solo si TODAS las páginas tienen el mismo título, una tabla del mismo ancho y una fila
        # agrupadora del mismo largo pero con otras entidades (ciudades, bancos, regiones...).
        first = page_groups[0] if page_groups else None
        repeated = bool(first) and n_pages > 1 and all(
            g[1] == first[1] and g[2] and g[3] == first[3] and len(g[2]) == len(first[2]) for g in page_groups
        ) and len({tuple(g[2]) for g in page_groups}) > 1
        if repeated:
            out.append(
                f"\n=== LAS {n_pages} PÁGINAS REPITEN LA MISMA TABLA CON OTRAS ENTIDADES ==="
            )
            for i, _, group, _w in page_groups:
                out.append(f"  página {i}: {group}")
            out.append(
                "  -> El reporte abarca TODAS las páginas: recórrelas y toma la entidad de la fila agrupadora "
                "de cada página (no la escribas a mano). Los títulos se toman de la primera página procesada."
            )
    return out


def document_numbers(file_path: str) -> Tuple[Set[float], Optional[str]]:
    """Números del documento (PDF o CSV), ya normalizados, y su separador decimal."""
    ext = file_path.lower().rsplit(".", 1)[-1]
    cells: List[str] = []
    text = ""
    if ext == "pdf":
        import pdfplumber

        with pdfplumber.open(file_path) as pdf:
            for p in pdf.pages[:40]:
                text += (p.extract_text() or "") + "\n"
                for t in p.find_tables():
                    for row in t.extract() or []:
                        cells.extend(_clean(c) for c in row if c)
        cells.extend(text.split())
    elif ext in ("csv", "txt"):
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            text = f.read()
        sample = text[:5000]
        delim = max([";", ",", "\t", "|"], key=sample.count)
        for row in csv.reader(text.splitlines(), delimiter=delim):
            cells.extend(_clean(c) for c in row if c)
    else:
        return set(), None

    dec = detect_decimal_separator(text) or "."
    numbers: Set[float] = set()
    for cell in cells:
        s = cell.replace(" ", "").replace("%", "").strip("()")
        if not s or not re.fullmatch(r"[-+]?\d[\d.,]*", s):
            continue
        if dec == ",":
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
        try:
            numbers.add(round(float(s), 6))
        except ValueError:
            continue
    return numbers, dec


def _in(v: float, numbers: Set[float]) -> bool:
    for cand in (v, round(v, 2), round(v, 4), round(v * 100, 4), round(v * 100, 2)):
        if round(cand, 6) in numbers:
            return True
    return False


def check_values_against_document(values: Iterable[Any], numbers: Set[float], dec: Optional[str]) -> Optional[str]:
    """Devuelve un mensaje de error si la mayoría de los valores no existen en el documento."""
    vals = []
    for v in values:
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if not math.isnan(f):
            vals.append(f)
    if len(numbers) < 20 or len(vals) < 10:
        return None
    # muestra repartida en todo el DataFrame
    step = max(1, len(vals) // 300)
    sample = vals[::step]
    missing = [v for v in sample if v != 0 and not _in(v, numbers)]
    nonzero = [v for v in sample if v != 0]
    if not nonzero or len(missing) / len(nonzero) < 0.3:
        return None
    hints = []
    scaled = [v for v in missing if _in(v / 100, numbers) or _in(v / 1000, numbers)]
    if len(scaled) >= 0.5 * len(missing):
        hints.append(
            f"la mayoría son el número del documento multiplicado por 100 o 1000: el documento usa '{dec}' "
            "como separador decimal (o hay espacios entre dígitos sin limpiar); convierte con ese separador"
        )
    else:
        hints.append("revisa que cada columna del documento se mapee a su índice real (columnas corridas) y que no se sumen o mezclen celdas")
    ejemplos = [f"{v:g}" for v in missing[:6]]
    return (
        f"{len(missing)} de {len(nonzero)} valores revisados no existen en el documento (ej. {ejemplos}): "
        + "; ".join(hints) + "."
    )
