"""Correcciones automáticas (sin IA) para fallas mecánicas del test de conversión.

Cuando el test falla por algo que se arregla igual en cualquier robot (tipo de la
columna 'fecha', niveles numéricos, orden de columnas, alias faltante), se corrige
aquí con código y se ahorra una llamada a Gemini.

La corrección del DataFrame se hace con una función anidada al inicio de
extraction() (_datax_normalize_df), compatible con la regla de 2 métodos, que
envuelve el DataFrame en cada `return metadata, df` de extraction().
"""

import ast
import re
from typing import List, Optional, Tuple

HELPER_NAME = "_datax_normalize_df"

# Se inserta tal cual (con la sangría de extraction) en el robot.
HELPER_CODE = r'''def _datax_normalize_df(df):
    """Normalize the melted DataFrame to the DATAX test contract (added by autofix)."""
    import datetime as _dt
    import re as _re
    import pandas as _pd

    if not isinstance(df, _pd.DataFrame) or df.empty:
        return df
    df = df.copy()

    def _to_text(value):
        if value is None or (not isinstance(value, str) and _pd.isna(value)):
            return None
        if isinstance(value, (_pd.Timestamp, _dt.datetime, _dt.date)):
            return value.strftime("%Y-%m-%d")
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        text = str(value)
        # "2025-01-31 00:00:00" (str of a Timestamp) -> "2025-01-31"
        if _re.match(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}", text):
            return text[:10]
        return text

    if "fecha" in df.columns:
        df["fecha"] = df["fecha"].map(_to_text)
    if "fecha" in df.columns and "valor" in df.columns:
        ordered = [c for c in df.columns if c not in ("fecha", "valor")] + ["fecha", "valor"]
        df = df[ordered]
    for col in df.columns[:-1]:
        if col != "fecha":
            df[col] = df[col].map(_to_text)
    return df
'''

META_HELPER_NAME = "_datax_fix_page_number"

META_HELPER_CODE = r'''def _datax_fix_page_number(meta):
    """Ensure metadata page_number is a positive int (platform_db may send 0 or None; added by autofix)."""
    if isinstance(meta, dict):
        try:
            page = int(meta.get("page_number") or 0)
        except (TypeError, ValueError):
            page = 0
        meta["page_number"] = page if page > 0 else 1
    return meta
'''

PDF_TITLES_HELPER_NAME = "_datax_pdf_titles"

PDF_TITLES_HELPER_CODE = r'''def _datax_pdf_titles(meta):
    """Titles = text lines above the top border of the page table (added by autofix)."""
    import pdfplumber

    if not isinstance(meta, dict):
        return meta
    try:
        page_no = int(meta.get("page_number") or 1)
    except (TypeError, ValueError):
        page_no = 1
    with pdfplumber.open(file_path) as pdf:
        page = pdf.pages[page_no - 1] if 1 <= page_no <= len(pdf.pages) else pdf.pages[0]
        tables = [
            t for t in page.find_tables()
            if len(t.rows) >= 3 and max((len(r.cells) for r in t.rows), default=0) >= 3
        ]
        if not tables:
            return meta
        table = max(tables, key=lambda t: (t.bbox[2] - t.bbox[0]) * (t.bbox[3] - t.bbox[1]))
        top = table.bbox[1]
        found = [
            " ".join(line["text"].split())
            for line in page.extract_text_lines()
            if line["bottom"] <= top + 1.5 and line["text"].strip()
        ]
    if found:
        meta["titles"] = found
    return meta
'''

# Etapas del test que esta normalización resuelve
DATAFRAME_STAGES = {"string_columns", "column_order", "fecha_format"}
DATETIME_HINT = re.compile(r"Timestamp|datetime|\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}")


def _find_class(tree: ast.Module, robot_code: str) -> Optional[ast.ClassDef]:
    classes = [n for n in tree.body if isinstance(n, ast.ClassDef)]
    return next((c for c in classes if c.name == robot_code), None) or (classes[0] if len(classes) == 1 else None)


def _find_extraction(tree: ast.Module, robot_code: str) -> Optional[ast.FunctionDef]:
    cls = _find_class(tree, robot_code)
    if not cls:
        return None
    return next((n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "extraction"), None)


def _extraction_returns(func: ast.FunctionDef) -> List[ast.Return]:
    """Returns propios de extraction() (sin entrar en funciones anidadas) que devuelven una tupla de 2."""
    found: List[ast.Return] = []

    def visit(node):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                continue
            if isinstance(child, ast.Return) and isinstance(child.value, ast.Tuple) and len(child.value.elts) == 2:
                found.append(child)
            visit(child)

    visit(func)
    return found


def _offset(lines: List[str], lineno: int, col: int) -> int:
    """Convierte (línea 1-based, columna en bytes UTF-8) a índice en el texto."""
    prefix = sum(len(l) for l in lines[: lineno - 1])
    line_bytes = lines[lineno - 1].encode("utf-8")
    return prefix + len(line_bytes[:col].decode("utf-8", errors="ignore"))


def _wrap_dataframe_returns(code: str, robot_code: str, index: int = 1, helper_name: str = HELPER_NAME) -> Tuple[str, int]:
    """Envuelve el elemento `index` de cada `return a, b` de extraction() con helper_name(...)."""
    extraction = _find_extraction(ast.parse(code), robot_code)
    if not extraction:
        return code, 0

    targets = []
    for ret in _extraction_returns(extraction):
        node = ret.value.elts[index]
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == helper_name:
            continue  # ya envuelto
        targets.append(node)
    if not targets:
        return code, 0

    lines = code.splitlines(keepends=True)
    spans = [
        (_offset(lines, n.lineno, n.col_offset), _offset(lines, n.end_lineno, n.end_col_offset))
        for n in targets
    ]
    for start, end in sorted(spans, reverse=True):
        code = code[:start] + f"{helper_name}({code[start:end]})" + code[end:]
    return code, len(spans)


def _insert_helper(code: str, robot_code: str, helper_name: str = HELPER_NAME, helper_code: str = HELPER_CODE) -> str:
    """Inserta el helper como función anidada al inicio de extraction()."""
    if f"def {helper_name}(" in code:
        return code
    extraction = _find_extraction(ast.parse(code), robot_code)
    if not extraction:
        return code
    body = extraction.body
    first = body[0]
    is_docstring = (
        isinstance(first, ast.Expr)
        and isinstance(getattr(first, "value", None), ast.Constant)
        and isinstance(first.value.value, str)
    )
    anchor = body[1] if is_docstring and len(body) > 1 else first

    lines = code.splitlines(keepends=True)
    indent = re.match(r"[ \t]*", lines[anchor.lineno - 1]).group(0)
    helper = "".join(
        (indent + line if line.strip() else line) for line in helper_code.splitlines(keepends=True)
    )
    insert_at = anchor.lineno - 1
    return "".join(lines[:insert_at]) + helper + "\n" + "".join(lines[insert_at:])


def _add_alias(code: str, robot_code: str) -> Tuple[str, bool]:
    tree = ast.parse(code)
    has_alias = any(
        isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "Robot" for t in n.targets)
        for n in tree.body
    )
    cls = _find_class(tree, robot_code)
    if has_alias or not cls:
        return code, False
    return code.rstrip() + f"\n\n\nRobot = {cls.name}\n", True


def try_autofix(code: str, robot_code: str, test_result: dict) -> Tuple[Optional[str], str]:
    """Intenta corregir sin IA la falla reportada por el test.

    Retorna (código_corregido, descripción) o (None, motivo) si no aplica.
    """
    stage = test_result.get("stage") or ""
    error = test_result.get("error") or ""
    try:
        ast.parse(code)
    except SyntaxError:
        return None, "el código no compila"

    fixes: List[str] = []
    new_code = code

    if stage == "class_lookup" or (stage == "standards" and "Falta el alias" in error):
        new_code, added = _add_alias(new_code, robot_code)
        if added:
            fixes.append("se agregó el alias Robot = <clase>")

    if stage == "metadata_contract" and "page_number" in error and "mayor que 0" in error:
        wrapped, count = _wrap_dataframe_returns(new_code, robot_code, index=0, helper_name=META_HELPER_NAME)
        if count:
            new_code = _insert_helper(wrapped, robot_code, META_HELPER_NAME, META_HELPER_CODE)
            fixes.append(f"page_number del metadata forzado a un int > 0 en {count} return(s) (platform_db envía 0/None)")

    if stage == "titles" and "borde superior de la tabla" in error:
        # PDF con tabla de bordes: los títulos son las líneas encima del borde superior
        wrapped, count = _wrap_dataframe_returns(new_code, robot_code, index=0, helper_name=PDF_TITLES_HELPER_NAME)
        if count:
            new_code = _insert_helper(wrapped, robot_code, PDF_TITLES_HELPER_NAME, PDF_TITLES_HELPER_CODE)
            fixes.append(f"títulos del PDF tomados de las líneas encima del borde de la tabla en {count} return(s)")

    if stage in DATAFRAME_STAGES:
        if stage == "fecha_format" and not DATETIME_HINT.search(error):
            # Fechas en texto con otro formato (ej. 31/01/2025): requiere entender el archivo -> IA
            return None, "la fecha está en un formato de texto que requiere lógica del reporte"
        wrapped, count = _wrap_dataframe_returns(new_code, robot_code)
        if count:
            new_code = _insert_helper(wrapped, robot_code)
            fixes.append(
                f"se normalizó el DataFrame en {count} return(s) de extraction(): "
                "fecha a 'YYYY-MM-DD', niveles a texto y columnas fecha/valor al final"
            )

    if not fixes or new_code == code:
        return None, f"no hay corrección automática para la etapa '{stage}'"
    try:
        ast.parse(new_code)
    except SyntaxError as exc:
        return None, f"la corrección automática produjo código inválido ({exc.msg})"
    return new_code, "; ".join(fixes)
