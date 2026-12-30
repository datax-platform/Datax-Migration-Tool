"""Detección genérica de títulos de un reporte (Excel, CSV o PDF).

Regla DATAX: los títulos (`titles` -> titulo1..N) son los textos que el documento trae
ENCIMA de la tabla: nombre del reporte, subtítulo o corte, tipo de cambio, unidad
(ej. "(En miles de bolivianos)"). Los encabezados de columnas NO son títulos, tampoco los
de grupo que van sobre varias columnas (ej. "C O N S O L I D A D O").

Este módulo encuentra esos textos sin conocer el reporte, para:
  - mostrárselos a la IA en la inspección de la muestra, y
  - validar en el test que `titles` no omita la unidad ni meta encabezados de columnas.

Calibrado contra los robots aprobados de data-processing-platform: solo marca como error
lo que es claramente incorrecto; lo dudoso se devuelve como aviso.
"""

import csv
import datetime
import os
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

# Textos de unidad: "(En miles de bolivianos)", "Expresado en millones de USD", "(Cifras en %)"...
UNIT_RE = re.compile(
    r"^\s*\(?\s*(en|expresad[oa]s?\s+en|cifras\s+en|valores\s+en|montos\s+en|unidad(?:es)?\s*:?)\s+"
    r"[^()]{2,80}\)?\s*$",
    re.IGNORECASE,
)
NUMERIC_TOKEN_RE = re.compile(r"^[-+(]?\$?\s*\d[\d.,\s]*\)?\s*%?$")
SPACED_LETTERS_RE = re.compile(r"^(?:\S\s){3,}\S$")  # "C O N S O L I D A D O"

Cell = Tuple[Optional[int], Any]  # (columna 1-based o None en PDF, valor)


def normalize(text: Any) -> str:
    if text is None:
        return ""
    return re.sub(r"\s+", " ", str(text)).strip().lower()


def _tokens(text: str) -> List[str]:
    return re.findall(r"[0-9a-záéíóúñü$%]+", normalize(text))


def is_unit_text(text: Any) -> bool:
    return bool(UNIT_RE.match(str(text or "")))


def _is_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return True
    s = str(value).strip()
    return bool(NUMERIC_TOKEN_RE.match(s)) if s else False


def _clean_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value)).strip()


def _analyze_rows(rows: Sequence[Sequence[Cell]]) -> Dict[str, Any]:
    """rows: filas de celdas (col, valor). Devuelve candidatos a título, unidades y encabezados."""
    cleaned = [[(c, v) for c, v in row if v is not None and str(v).strip() != ""] for row in rows]

    def texts(idx: int) -> List[Cell]:
        return [(c, v) for c, v in cleaned[idx] if not _is_number(v)]

    data_start = next((i for i, cells in enumerate(cleaned) if sum(1 for _, v in cells if _is_number(v)) >= 2), None)
    if data_start is None:
        return {"candidates": [], "units": [], "header_values": [], "data_start_index": None}

    # Columna de etiquetas: la primera columna con texto en las filas de datos
    label_cols = [min(c for c, _ in cleaned[i]) for i in range(data_start, min(len(cleaned), data_start + 15))
                  if cleaned[i] and all(c is not None for c, _ in cleaned[i])]
    label_col = min(label_cols) if label_cols else None

    # Fila de encabezados: la más cercana sobre los datos con >= 3 textos (entre ella y los datos puede
    # haber filas de sección de un solo texto, ej. "BANCOS MÚLTIPLES", que no son títulos).
    header_rows: List[int] = []
    i = data_start - 1
    while i >= 0 and i >= data_start - 6:
        if len(texts(i)) >= 3:
            header_rows.insert(0, i)
            j = i - 1
            while j >= 0 and (len(texts(j)) >= 3 or (not cleaned[j] and j >= 1 and len(texts(j - 1)) >= 3)):
                if cleaned[j]:
                    header_rows.insert(0, j)
                j -= 1
            break
        i -= 1
    if not header_rows and data_start > 0:
        prev = texts(data_start - 1)
        if len(prev) >= 2 and not any(is_unit_text(v) for _, v in prev):
            header_rows = [data_start - 1]

    def is_column_group_row(idx: int) -> bool:
        """Fila de agrupadores sobre las columnas de datos (no empieza en la columna de etiquetas)."""
        row = [(c, v) for c, v in texts(idx) if not is_unit_text(v)]
        if not row:
            return False
        if all(SPACED_LETTERS_RE.match(_clean_text(v)) for _, v in row):
            return True
        return label_col is not None and all(c is not None and c > label_col for c, _ in row)

    # Filas inmediatamente encima del encabezado que son agrupadores de columnas también son encabezado
    top = header_rows[0] if header_rows else data_start
    k = top - 1
    while k >= 0 and (not cleaned[k] or is_column_group_row(k)):
        if cleaned[k]:
            header_rows.insert(0, k)
        k -= 1

    title_zone_end = header_rows[0] if header_rows else data_start
    candidates: List[str] = []
    units: List[str] = []
    header_values: List[str] = []
    for r in range(title_zone_end):
        for _, v in cleaned[r]:
            text = _clean_text(v)
            if not text or _is_number(text) or text in candidates:
                continue
            if SPACED_LETTERS_RE.match(text):
                header_values.append(text)
                continue
            candidates.append(text)
            if is_unit_text(text):
                units.append(text)

    for r in header_rows:
        for _, v in cleaned[r]:
            text = _clean_text(v)
            if is_unit_text(text):
                # Una unidad dentro del bloque de encabezados sigue siendo un título
                if text not in candidates:
                    candidates.append(text)
                    units.append(text)
            elif text and not _is_number(text):
                header_values.append(text)

    return {"candidates": candidates, "units": units, "header_values": header_values, "data_start_index": data_start}


def _sheet_rows_xlsx(ws, max_row: int = 60) -> List[List[Cell]]:
    return [
        [(ci, v) for ci, v in enumerate(row, start=1)]
        for row in ws.iter_rows(min_row=1, max_row=max_row, values_only=True)
    ]


def _load_xlsx(file_path: str, page_number: int, sheet_name: Optional[str]):
    import openpyxl

    wb = openpyxl.load_workbook(file_path, data_only=True, read_only=True)
    names = wb.sheetnames
    if sheet_name and sheet_name in names:
        target = sheet_name
    elif page_number and 1 <= page_number <= len(names):
        target = names[page_number - 1]
    else:
        target = names[0]
    rows = _sheet_rows_xlsx(wb[target])
    all_texts = [
        _clean_text(v) for name in names for row in _sheet_rows_xlsx(wb[name]) for _, v in row
        if v is not None and not _is_number(v)
    ]
    wb.close()
    return rows, all_texts


def _load_xls(file_path: str, page_number: int, sheet_name: Optional[str]):
    import pandas as pd

    xl = pd.ExcelFile(file_path)
    names = xl.sheet_names
    if sheet_name in names:
        target = sheet_name
    elif page_number and 1 <= page_number <= len(names):
        target = names[page_number - 1]
    else:
        target = names[0]

    def sheet_rows(name):
        df = pd.read_excel(file_path, sheet_name=name, header=None, nrows=60)
        return [[(ci, None if pd.isna(v) else v) for ci, v in enumerate(row, start=1)] for row in df.values.tolist()]

    rows = sheet_rows(target)
    all_texts = [_clean_text(v) for name in names[:15] for row in sheet_rows(name) for _, v in row
                 if v is not None and not _is_number(v)]
    return rows, all_texts


def _load_csv(file_path: str):
    with open(file_path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
        sample = f.read(20000)
    try:
        delim = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        # Las líneas de título sin separadores confunden al Sniffer: usar el separador más frecuente
        lines = sample.splitlines()[:60]
        delim = max(",;\t|", key=lambda d: sum(line.count(d) for line in lines))
    rows = [[(ci, v) for ci, v in enumerate(row, start=1)]
            for row in csv.reader(sample.splitlines()[:60], delimiter=delim)]
    all_texts = [_clean_text(v) for row in rows for _, v in row if v and not _is_number(v)]
    return rows, all_texts


def _load_pdf(file_path: str, page_number: int):
    import pdfplumber

    with pdfplumber.open(file_path) as pdf:
        idx = page_number - 1 if page_number and 1 <= page_number <= len(pdf.pages) else 0
        text = pdf.pages[idx].extract_text() or ""
        all_text = " ".join((p.extract_text() or "") for p in pdf.pages[:10])
    rows: List[List[Cell]] = []
    for line in text.splitlines()[:80]:
        line = line.strip()
        if not line:
            rows.append([])
            continue
        tokens = line.split()
        if sum(1 for t in tokens if _is_number(t)) >= 2:
            rows.append([(None, t) for t in tokens])  # fila de datos
        elif len(re.split(r"\s{2,}", line)) >= 3:
            rows.append([(None, t) for t in re.split(r"\s{2,}", line)])  # probable encabezado
        else:
            rows.append([(None, line)])  # una línea = un texto
    return rows, [all_text]


DATE_TOKEN_RE = re.compile(r"^\d{1,4}[/-]\d{1,2}[/-]\d{1,4}$")
PAGE_NUMBER_RE = re.compile(r"^(p[aá]g(ina)?\.?\s*)?\d{1,3}(\s*(de|/)\s*\d{1,3})?$", re.IGNORECASE)


def _row_numeric_count(text: str) -> int:
    return sum(1 for t in str(text).split() if _is_number(t) or DATE_TOKEN_RE.match(t))


def pdf_table_layout(file_path: str, page_number: Optional[int] = 1) -> Optional[Dict[str, Any]]:
    """Ubica la tabla principal de una página PDF por su borde (pdfplumber).

    Devuelve None si la página no tiene una tabla con bordes detectable. Si la tiene:
      - candidates: líneas de texto que están ENCIMA del borde superior de la tabla (títulos)
      - table_lines: líneas sin datos que están DENTRO de la tabla (fila agrupadora, encabezados
        de columnas, fila de fechas, secciones): ninguna de ellas es un título
      - header_values: celdas de texto de las filas de encabezado (antes de la primera fila de datos)
    """
    import pdfplumber

    with pdfplumber.open(file_path) as pdf:
        if not pdf.pages:
            return None
        idx = page_number - 1 if page_number and 1 <= page_number <= len(pdf.pages) else 0
        page = pdf.pages[idx]
        tables = [
            t for t in page.find_tables()
            if len(t.rows) >= 3 and max((len(r.cells) for r in t.rows), default=0) >= 3
        ]
        if not tables:
            return None
        table = max(tables, key=lambda t: (t.bbox[2] - t.bbox[0]) * (t.bbox[3] - t.bbox[1]))
        x0, top, x1, bottom = table.bbox
        lines = page.extract_text_lines() or []
        rows = table.extract() or []

    candidates: List[str] = []
    table_lines: List[str] = []
    for ln in lines:
        text = _clean_text(ln.get("text", ""))
        if not text:
            continue
        if ln["bottom"] <= top + 1.5:
            if not PAGE_NUMBER_RE.match(text):
                candidates.append(text)
        elif ln["top"] >= top - 1.5 and ln["bottom"] <= bottom + 1.5 and _row_numeric_count(text) < 2:
            table_lines.append(text)
        elif ln["top"] >= top - 1.5 and ln["bottom"] <= bottom + 1.5 and all(
            DATE_TOKEN_RE.match(t) for t in text.split()
        ):
            table_lines.append(text)  # fila de fechas del encabezado

    header_values: List[str] = []
    for row in rows:
        cells = [_clean_text(c) for c in row if c is not None and _clean_text(c)]
        if sum(1 for c in cells if _is_number(c.replace(" ", "").rstrip("%"))) >= 2:
            break  # primera fila de datos
        header_values.extend(cells)

    units = [c for c in candidates if is_unit_text(c)]
    return {
        "candidates": candidates,
        "units": units,
        "header_values": header_values,
        "table_lines": table_lines,
        "layout": "pdf_table",
    }


def extract_title_candidates(file_path: str, page_number: Optional[int] = 1, sheet_name: Optional[str] = None) -> Dict[str, Any]:
    """Devuelve {'candidates', 'units', 'header_values', 'document_text', 'source'}."""
    ext = os.path.splitext(file_path)[1].lower()
    page = page_number or 1
    empty = {"candidates": [], "units": [], "header_values": [], "document_text": ""}
    try:
        if ext in (".xlsx", ".xlsm"):
            rows, all_texts = _load_xlsx(file_path, page, sheet_name)
        elif ext == ".xls":
            rows, all_texts = _load_xls(file_path, page, sheet_name)
        elif ext in (".csv", ".txt"):
            rows, all_texts = _load_csv(file_path)
        elif ext == ".pdf":
            rows, all_texts = _load_pdf(file_path, page)
            layout = None
            try:
                layout = pdf_table_layout(file_path, page)
            except Exception:
                layout = None
            if layout and layout["candidates"]:
                layout["document_text"] = normalize(" ".join(all_texts))
                layout["source"] = ext
                return layout
        else:
            return {**empty, "source": f"formato {ext} no soportado"}
    except Exception as exc:
        return {**empty, "source": f"error: {str(exc)[:120]}"}
    result = _analyze_rows(rows)
    result["document_text"] = normalize(" ".join(all_texts))
    result["source"] = ext
    return result


# ---------------------------------------------------------------------------
# Notas al pie (nota1..N)
# ---------------------------------------------------------------------------
# Regla DATAX: las notas son los textos que el documento trae DEBAJO de la tabla (FUENTE,
# ELABORACIÓN, NOTAS, aclaraciones). Cada fila (Excel/CSV) o línea (PDF) es una nota propia, en
# orden de lectura. Formato de cada nota:
#   - "ETIQUETA" + ": valor"        -> "ETIQUETA: valor"   (ej. "FUENTE: Banco Central de Bolivia")
#   - "NOTA(S)"  + ": valor"        -> "valor"             (la etiqueta NOTAS solo encabeza la lista)
#   - ": valor" (continuación)      -> "valor"
#   - otro texto                     -> las celdas de la fila unidas con un espacio
# El robot las agrega como columnas constantes nota1..notaN al INICIO del DataFrame, de modo que
# insert_metadata deja el orden final: file, titulo1..N, nota1..N, nv1..nvN, fecha, valor.

NOTE_LABEL_ONLY_RE = re.compile(r"^(nota|notas|note|notes|obs\.?|observaci[oó]n(es)?)\s*:?\s*$", re.IGNORECASE)
NOTE_FIELD_LABEL_RE = re.compile(r"^(fuente|fuentes|elaboraci[oó]n|elaborado\s+por|source)$", re.IGNORECASE)
# Una nota con estas formas confirma que la zona bajo la tabla son notas (no datos sueltos)
NOTE_CONFIDENT_RE = re.compile(r"^(fuente|fuentes|elaboraci[oó]n|source|nota|notas|note)\b", re.IGNORECASE)
MAX_NOTES = 30


def format_note_row(texts: Sequence[Any]) -> str:
    """Une las celdas de una fila de notas con el formato DATAX (ver arriba)."""
    parts = [_clean_text(t) for t in texts if t is not None and _clean_text(t)]
    if not parts:
        return ""
    label = None
    first_label = parts[0].rstrip(":").strip()
    if len(parts) >= 2 and (
        parts[1].startswith(":") or parts[0].endswith(":")
        or (NOTE_LABEL_ONLY_RE.match(parts[0]) is not None)
        or (NOTE_FIELD_LABEL_RE.match(first_label) is not None)
    ):
        label, rest = first_label, [parts[1].lstrip(":").strip()] + parts[2:]
    elif parts[0].startswith(":"):
        rest = [parts[0].lstrip(":").strip()] + parts[1:]
    else:
        m = re.match(r"^([^:]{1,30}?)\s*:\s*(.+)$", parts[0])
        if m and NOTE_LABEL_ONLY_RE.match(m.group(1)):
            rest = [m.group(2)] + parts[1:]  # "NOTAS: p Información preliminar." en una sola celda
        else:
            return " ".join(parts)
    value = " ".join(p for p in rest if p)
    if label is None or NOTE_LABEL_ONLY_RE.match(label):
        return value
    return f"{label}: {value}" if value else label


def _notes_from_rows(rows: Sequence[Sequence[Cell]]) -> List[str]:
    """Filas después de la última fila de datos (>= 2 números) -> notas."""
    cleaned = [[(c, v) for c, v in row if v is not None and str(v).strip() != ""] for row in rows]
    last_data = None
    for i, cells in enumerate(cleaned):
        if sum(1 for _, v in cells if _is_number(v)) >= 2:
            last_data = i
    if last_data is None:
        return []
    notes: List[str] = []
    for cells in cleaned[last_data + 1:]:
        if len(cells) > 3 or any(isinstance(v, (datetime.date, datetime.time)) for _, v in cells):
            notes = []  # fila con forma de datos (muchas celdas o fechas): las notas empiezan después
            continue
        texts = [v for _, v in sorted(cells, key=lambda cv: (cv[0] or 0)) if not _is_number(v)]
        note = format_note_row(texts)
        if note and not PAGE_NUMBER_RE.match(note):
            notes.append(note)
    return notes


def _finalize_notes(notes: List[str], source: str) -> Dict[str, Any]:
    notes = [n for n in notes if not NOTE_LABEL_ONLY_RE.match(n)]
    if len(notes) > MAX_NOTES:
        return {"notes": [], "confidence": "baja", "source": source}
    confident = any(NOTE_CONFIDENT_RE.match(n) for n in notes)
    return {"notes": notes, "confidence": "alta" if confident else "baja", "source": source}


def _all_rows_xlsx(file_path: str, page_number: int, sheet_name: Optional[str], max_row: int = 5000):
    import openpyxl

    wb = openpyxl.load_workbook(file_path, data_only=True, read_only=True)
    names = wb.sheetnames
    if sheet_name and sheet_name in names:
        target = sheet_name
    elif page_number and 1 <= page_number <= len(names):
        target = names[page_number - 1]
    else:
        target = names[0]
    rows = _sheet_rows_xlsx(wb[target], max_row=max_row)
    wb.close()
    return rows


def _all_rows_xls(file_path: str, page_number: int, sheet_name: Optional[str]):
    import pandas as pd

    names = pd.ExcelFile(file_path).sheet_names
    if sheet_name in names:
        target = sheet_name
    elif page_number and 1 <= page_number <= len(names):
        target = names[page_number - 1]
    else:
        target = names[0]
    df = pd.read_excel(file_path, sheet_name=target, header=None)
    return [[(ci, None if pd.isna(v) else v) for ci, v in enumerate(row, start=1)] for row in df.values.tolist()]


def _all_rows_csv(file_path: str):
    with open(file_path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
        content = f.read()
    sample = content[:20000]
    try:
        delim = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        lines = sample.splitlines()[:60]
        delim = max(",;\t|", key=lambda d: sum(line.count(d) for line in lines))
    return [[(ci, v) for ci, v in enumerate(row, start=1)] for row in csv.reader(content.splitlines(), delimiter=delim)]


def _pdf_notes(file_path: str, page_number: int) -> List[str]:
    import pdfplumber

    with pdfplumber.open(file_path) as pdf:
        if not pdf.pages:
            return []
        idx = page_number - 1 if page_number and 1 <= page_number <= len(pdf.pages) else 0
        page = pdf.pages[idx]
        tables = [
            t for t in page.find_tables()
            if len(t.rows) >= 3 and max((len(r.cells) for r in t.rows), default=0) >= 3
        ]
        lines = page.extract_text_lines() or []
        if tables:
            bottom = max(tables, key=lambda t: (t.bbox[2] - t.bbox[0]) * (t.bbox[3] - t.bbox[1])).bbox[3]
            below = [ln for ln in lines if ln["top"] >= bottom - 1.5]
        else:
            last = max((i for i, ln in enumerate(lines) if _row_numeric_count(ln.get("text", "")) >= 2), default=None)
            below = lines[last + 1:] if last is not None else []
        # Si bajo el borde aún hay líneas con datos, la tabla sigue (otra tabla o una sin borde)
        def looks_like_data(text: str) -> bool:
            n = _row_numeric_count(text)
            return n >= 2 and n >= 0.4 * max(1, len(text.split()))

        last_below = max((i for i, ln in enumerate(below) if looks_like_data(ln.get("text", ""))), default=None)
        if last_below is not None:
            below = below[last_below + 1:]
    notes: List[str] = []
    for ln in below:
        note = format_note_row([ln.get("text", "")])
        if note and not PAGE_NUMBER_RE.match(note):
            notes.append(note)
    return notes


def extract_note_candidates(file_path: str, page_number: Optional[int] = 1, sheet_name: Optional[str] = None) -> Dict[str, Any]:
    """Devuelve {'notes': [...], 'confidence': 'alta'|'baja', 'source'}: textos debajo de la tabla, con formato DATAX.

    confidence 'alta' = alguna nota es FUENTE/ELABORACIÓN/NOTA: la zona es de notas con seguridad.
    """
    ext = os.path.splitext(file_path)[1].lower()
    page = page_number or 1
    try:
        if ext in (".xlsx", ".xlsm"):
            notes = _notes_from_rows(_all_rows_xlsx(file_path, page, sheet_name))
        elif ext == ".xls":
            notes = _notes_from_rows(_all_rows_xls(file_path, page, sheet_name))
        elif ext in (".csv", ".txt"):
            notes = _notes_from_rows(_all_rows_csv(file_path))
        elif ext == ".pdf":
            notes = _pdf_notes(file_path, page)
        else:
            return {"notes": [], "confidence": "baja", "source": f"formato {ext} no soportado"}
    except Exception as exc:
        return {"notes": [], "confidence": "baja", "source": f"error: {str(exc)[:120]}"}
    return _finalize_notes(notes, ext)


METADATA_COLUMN_RE = re.compile(r"^(file|titulo\d+|nota\d+)$", re.IGNORECASE)


def is_metadata_column(name: Any) -> bool:
    """file, titulo1..N y nota1..N: metadato del documento, nunca niveles a revisar (columns_to_review)."""
    return bool(METADATA_COLUMN_RE.match(str(name or "").strip()))


def note_columns(columns: Sequence[Any]) -> List[str]:
    return [str(c) for c in columns if re.match(r"^nota\d+$", str(c).strip().lower())]


def check_notes(df, info: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    """Compara las columnas nota1..N del DataFrame del robot con las notas al pie del documento.

    Devuelve (errores, avisos).
    """
    expected = info.get("notes") or []
    cols = [str(c) for c in df.columns]
    ncols = note_columns(cols)
    errors: List[str] = []
    warnings: List[str] = []

    if ncols:
        wanted = [f"nota{i}" for i in range(1, len(ncols) + 1)]
        if ncols != wanted:
            errors.append(f"Las columnas de notas deben llamarse {wanted} y estar en ese orden. Recibidas: {ncols}.")
        if cols[: len(ncols)] != ncols:
            errors.append(
                f"Las columnas {ncols} deben ser las PRIMERAS del DataFrame (antes de nv1), para que tras "
                f"insert_metadata queden después de titulo1..N. Orden actual: {cols}."
            )
        for c in ncols:
            vals = df[c].dropna().astype(str).unique()
            if len(vals) != 1 or df[c].isna().any():
                errors.append(f"{c} debe tener el MISMO texto en todas las filas (es una nota del documento).")
    if not expected:
        if ncols:
            warnings.append(f"No se detectaron notas debajo de la tabla, pero el robot devuelve {ncols}.")
        return errors, warnings

    if not ncols:
        errors.append(
            f"El documento trae {len(expected)} nota(s) debajo de la tabla y el DataFrame no tiene columnas "
            f"nota1..nota{len(expected)}. Notas detectadas, en orden: {expected}."
        )
        return errors, warnings

    got = [normalize(df[c].dropna().astype(str).iloc[0]) if df[c].notna().any() else "" for c in ncols]
    exp = [normalize(n) for n in expected]
    if len(got) != len(exp):
        errors.append(f"El documento trae {len(exp)} notas y el robot devuelve {len(got)}. Notas esperadas: {expected}.")
    for i, (g, e) in enumerate(zip(got, exp), start=1):
        if g != e:
            errors.append(f"nota{i} = {g!r} y el documento trae {expected[i - 1]!r}.")
    return errors, warnings


def _appears_in_document(title_norm: str, info: Dict[str, Any]) -> bool:
    cands = [normalize(c) for c in info.get("candidates", [])]
    doc = info.get("document_text", "")
    if any(title_norm in c or c in title_norm for c in cands) or title_norm in doc:
        return True
    toks = _tokens(title_norm)
    if not toks:
        return True
    doc_tokens = set(_tokens(doc)) | {t for c in cands for t in _tokens(c)}
    return sum(1 for t in toks if t in doc_tokens) / len(toks) >= 0.75


def check_titles(titles: Any, info: Dict[str, Any], data_values: Optional[set] = None) -> Tuple[List[str], List[str]]:
    """Compara los títulos del robot con los detectados en el documento.

    Devuelve (errores, avisos). Errores: encabezados de columnas como título, unidad mezclada o
    ausente, texto que no existe en el documento. Avisos: textos de encabezado omitidos.
    """
    candidates = info.get("candidates") or []
    if not candidates:
        return [], []
    titles = list(titles) if isinstance(titles, (list, tuple)) else [titles]
    header_norm = {normalize(h) for h in (info.get("header_values") or []) if len(normalize(h)) > 1}
    norm_titles = [normalize(t) for t in titles]
    table_lines = {normalize(x) for x in (info.get("table_lines") or []) if len(normalize(x)) > 2}
    cand_norm = {normalize(c) for c in candidates}
    errors: List[str] = []
    warnings: List[str] = []

    for idx, (raw, t) in enumerate(zip(titles, norm_titles), start=1):
        if not t:
            errors.append(f"titulo{idx} está vacío.")
            continue
        if t in table_lines and t not in cand_norm:
            errors.append(
                f"titulo{idx} ({str(raw)[:80]!r}) es una fila DENTRO de la tabla (fila agrupadora, encabezado de "
                "columnas, fila de fechas o sección), no un título. Los títulos son solo las líneas que están "
                "encima del borde superior de la tabla."
            )
            continue
        leaked = [h for h in header_norm if re.search(rf"(^|\s){re.escape(h)}($|\s)", t)]
        covered = sum(len(h) for h in leaked)
        if len(leaked) >= 3 and covered >= 0.5 * len(t.replace(" ", "")):
            errors.append(
                f"titulo{idx} ({str(raw)[:80]!r}) es la fila de ENCABEZADOS de columnas "
                f"(contiene {sorted(leaked)[:4]}…), no un título. Los títulos son solo los textos encima de la tabla."
            )
            continue
        units_inside = [u for u in info.get("units", []) if normalize(u) in t and normalize(u) != t]
        if units_inside:
            errors.append(
                f"titulo{idx} ({str(raw)[:80]!r}) mezcla otro texto con la unidad {units_inside[0]!r}: "
                "la unidad debe ser un título propio porque en el documento es un texto separado."
            )
            continue
        if not _appears_in_document(t, info):
            errors.append(
                f"titulo{idx} ({str(raw)[:80]!r}) no aparece en el documento (¿texto inventado o quemado en el código?)."
            )

    for unit in info.get("units", []):
        if not any(normalize(unit) in t for t in norm_titles):
            errors.append(f"Falta el título de unidad {unit!r}, que el documento trae encima de la tabla.")

    if info.get("source") != ".pdf" or info.get("layout") == "pdf_table":
        for cand in candidates:
            nc = normalize(cand)
            if len(nc) >= 4 and not is_unit_text(cand) and not any(nc in t or t in nc for t in norm_titles if t):
                warnings.append(f"El encabezado {cand!r} del documento no está en titles.")

    return errors, warnings
