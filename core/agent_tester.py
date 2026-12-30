"""Validador y ejecutor dinámico para el bucle de auto-corrección de robots generados.

El validador de conversión replica, paso a paso y en el mismo orden, las aserciones
de test_conversion.py. Si un robot pasa aquí, debe pasar el test oficial.
"""

import os
import re
import json
import ast
import sys
import types
import tempfile
import traceback
import importlib.util
from typing import Dict, Any, List, Optional
import pandas as pd


def _ensure_platform_mock_modules():
    """Garantiza que los imports oficiales de data-processing-platform funcionen durante el testeo dinámico."""
    try:
        import conversion_tools
    except ImportError:
        conversion_tools = None

    try:
        import download_tools
    except ImportError:
        download_tools = None

    class Conversion_Base:
        pass

    class Download_Base:
        pass

    for mod_name in ["models", "models.conversion", "models.conversion.tools", "models.download", "models.download.tools"]:
        if mod_name not in sys.modules:
            sys.modules[mod_name] = types.ModuleType(mod_name)

    if "models.conversion.Conversion_Base" not in sys.modules:
        cb_mod = types.ModuleType("models.conversion.Conversion_Base")
        cb_mod.Conversion_Base = Conversion_Base
        sys.modules["models.conversion.Conversion_Base"] = cb_mod

    if conversion_tools:
        sys.modules["models.conversion.tools.conversion_tools"] = conversion_tools

    if "models.download.Download_Base" not in sys.modules:
        db_mod = types.ModuleType("models.download.Download_Base")
        db_mod.Download_Base = Download_Base
        sys.modules["models.download.Download_Base"] = db_mod

    if download_tools:
        sys.modules["models.download.tools.download_tools"] = download_tools


def static_check_code(code_str: str, robot_code: str, robot_type: str = "conversion") -> List[str]:
    """Revisión estática de los estándares DATAX que no requiere ejecutar el código."""
    problems: List[str] = []
    try:
        tree = ast.parse(code_str)
    except SyntaxError as exc:
        return [f"SyntaxError en la línea {exc.lineno}: {exc.msg}"]

    classes = [n for n in tree.body if isinstance(n, ast.ClassDef)]
    target = next((c for c in classes if c.name == robot_code), None)
    if not target:
        problems.append(f"No existe la clase '{robot_code}' (el nombre de clase debe ser igual al código del robot).")

    has_alias = any(
        isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "Robot" for t in n.targets)
        for n in tree.body
    )
    if not has_alias:
        problems.append(f"Falta el alias al final del archivo: Robot = {robot_code}")

    for node in ast.walk(tree):
        if isinstance(node, ast.Try):
            if any(isinstance(b, (ast.Import, ast.ImportFrom)) for b in node.body):
                problems.append("Hay imports dentro de try/except; los imports deben ser directos.")
                break

    if robot_type == "conversion":
        if "from models.conversion.Conversion_Base import Conversion_Base" not in code_str:
            problems.append("Falta el import oficial: from models.conversion.Conversion_Base import Conversion_Base")
        if target:
            methods = [n.name for n in target.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            extra = [m for m in methods if m not in ("extraction", "validate_data_results")]
            if extra:
                problems.append(
                    f"Regla de 2 métodos: la clase solo puede tener extraction() y validate_data_results(). "
                    f"Sobran: {extra} (mueve las funciones auxiliares dentro de extraction())."
                )
            for required in ("extraction", "validate_data_results"):
                if required not in methods:
                    problems.append(f"Falta el método obligatorio {required}().")
        if re.search(r"insert_metadata\s*\(", code_str):
            problems.append("No llames a insert_metadata() dentro del robot; el test/orquestador lo invoca.")
        if re.search(r"return\s+[\"']\d{4}-\d{2}-\d{2}[\"']", code_str) or re.search(
            r"^\s*\w+\s*=\s*[\"']\d{4}-\d{2}-\d{2}[\"']", code_str, re.M
        ):
            problems.append(
                "Hay una fecha quemada (ej. cut_date = '2026-09-30'); la fecha debe salir del archivo. "
                "Si no se encuentra, lanza un error en lugar de usar un valor fijo."
            )
        if re.search(r"\bif\b[^\n]*\b\w+\s+in\s+[\[\(\{]\s*\d+\s*,\s*\d+", code_str):
            problems.append(
                "Hay números de fila quemados (ej. if r in [7, 24, 29]); las filas deben detectarse por contenido, "
                "formato o celdas pivote, porque cambian entre publicaciones."
            )
        if re.search(r"\bif\b[^\n]*\s+in\s+[\[\(\{]\s*[\"'][^\"'\n]{6,}[\"']\s*,\s*[\"']", code_str):
            problems.append(
                "Hay una lista quemada de nombres de rubros/entidades en una condición "
                "(ej. if x in ['BANCO DE DESARROLLO P.', 'TOTAL SISTEMA']); usa celdas pivote, negrita o sangría."
            )
    else:
        if "from models.download.Download_Base import Download_Base" not in code_str:
            problems.append("Falta el import oficial: from models.download.Download_Base import Download_Base")

    return problems


def _method_source(code_str: str, robot_code: str, method: str) -> str:
    try:
        tree = ast.parse(code_str)
    except SyntaxError:
        return ""
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name in (robot_code, "Robot"):
            for fn in node.body:
                if isinstance(fn, ast.FunctionDef) and fn.name == method:
                    return ast.get_source_segment(code_str, fn) or ""
    return ""


def _load_robot_class(code_str: str, robot_code: str, prefix: str):
    """Escribe el código a un archivo temporal, lo importa y devuelve (clase, tmp_path)."""
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as tmp_file:
        tmp_file.write(code_str)
        tmp_path = tmp_file.name

    safe_code = re.sub(r"\W", "_", robot_code)
    module_name = f"{prefix}_{safe_code}"
    spec = importlib.util.spec_from_file_location(module_name, tmp_path)
    if not spec or not spec.loader:
        raise ImportError("No se pudo crear spec para el módulo.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(module_name, None)
    robot_cls = getattr(module, "Robot", None) or getattr(module, robot_code, None)
    return robot_cls, tmp_path


def _fail(stage: str, error: str, logs: List[str], **extra) -> Dict[str, Any]:
    logs.append(f"[FAIL] {stage}: {error.splitlines()[0] if error else ''}")
    return {"success": False, "stage": stage, "error": error, "logs": logs, **extra}


def test_conversion_robot_code(
    code_str: str,
    robot_code: str,
    sample_file_path: str,
    key_words: Optional[str] = "",
    page_number: Optional[int] = 1,
    decimal_separator: str = ",",
    template_path: str = "",
) -> Dict[str, Any]:
    """Ejecuta el robot de conversión contra la muestra con las mismas aserciones de test_conversion.py."""
    _ensure_platform_mock_modules()
    from conversion_tools import insert_metadata, verify_values, is_all_string_or_nan

    logs: List[str] = []

    if not code_str or not code_str.strip():
        return _fail("precheck", "El código del robot está vacío.", logs)
    if not sample_file_path or not os.path.isfile(sample_file_path):
        return _fail("precheck", f"El archivo muestra '{sample_file_path}' no existe en disco.", logs)

    static_problems = static_check_code(code_str, robot_code, "conversion")
    if static_problems and static_problems[0].startswith("SyntaxError"):
        return _fail("syntax", static_problems[0], logs)
    for p in static_problems:
        logs.append(f"[WARN estándar] {p}")
    logs.append("[OK] Sintaxis válida")

    tmp_path = None
    try:
        robot_cls, tmp_path = _load_robot_class(code_str, robot_code, "dynamic_robot")
        if not robot_cls:
            return _fail("class_lookup", f"No se encontró la clase '{robot_code}' ni el alias 'Robot'.", logs)
        logs.append("[OK] Import y clase encontrada")

        robot_instance = robot_cls()
        for m in ("extraction", "validate_data_results"):
            if not hasattr(robot_instance, m):
                return _fail("methods", f"El robot no tiene el método '{m}'.", logs)

        # --- Igual que test_conversion.py ---
        extraction_res = robot_instance.extraction(
            file_path=sample_file_path,
            key_words=key_words,
            template_path=template_path,
            page_number=page_number,
        )
        if not isinstance(extraction_res, tuple) or len(extraction_res) != 2:
            return _fail(
                "extraction_contract",
                f"extraction() debe retornar una tupla (metadata_dict, df_melted). Retornó: {type(extraction_res).__name__}",
                logs,
            )
        report_dict, report_df = extraction_res
        logs.append("[OK] extraction() retornó (dict, df)")

        expected_keys = {"file_name", "titles", "page_number"}
        if not isinstance(report_dict, dict):
            return _fail("metadata_contract", f"El primer elemento debe ser dict. Retornó: {type(report_dict).__name__}", logs)
        if set(report_dict.keys()) != expected_keys:
            return _fail(
                "metadata_contract",
                f"metadata_dict debe tener exactamente las llaves {sorted(expected_keys)}. Recibidas: {sorted(report_dict.keys())}",
                logs,
            )
        if not isinstance(report_dict["file_name"], str) or not report_dict["file_name"]:
            return _fail("metadata_contract", "metadata_dict['file_name'] debe ser un string no vacío.", logs)
        if not isinstance(report_dict["titles"], list):
            return _fail("metadata_contract", "metadata_dict['titles'] debe ser una LISTA de strings.", logs)
        if not isinstance(report_dict["page_number"], int) or isinstance(report_dict["page_number"], bool) or report_dict["page_number"] <= 0:
            return _fail(
                "metadata_contract",
                f"metadata_dict['page_number'] debe ser un int mayor que 0 (devolvió {report_dict['page_number']!r} "
                f"y el parámetro recibido fue page_number={page_number!r}). En platform_db page_number puede ser 0 o NULL: "
                "devuelve el número 1-based de la hoja/página realmente procesada, nunca int(page_number) a ciegas.",
                logs,
            )
        logs.append(f"[OK] Metadata válida (titles={report_dict['titles']})")

        if not isinstance(report_df, pd.DataFrame):
            return _fail("dataframe", f"El segundo elemento debe ser un DataFrame. Retornó: {type(report_df).__name__}", logs)
        if report_df.empty:
            return _fail("dataframe", "El DataFrame resultante está vacío (0 filas extraídas).", logs)
        cols = list(report_df.columns)
        if len(cols) <= 2:
            return _fail("dataframe", f"El DataFrame debe tener más de 2 columnas (nv1..nvN, fecha, valor). Columnas: {cols}", logs)
        logs.append(f"[OK] DataFrame con {len(report_df)} filas y columnas {cols}")

        # Títulos: deben ser los textos que el documento trae encima de la tabla (Excel, CSV o PDF)
        from core.title_detection import (
            extract_title_candidates, check_titles, extract_note_candidates, check_notes, note_columns,
        )

        # Notas: textos DEBAJO de la tabla (FUENTE, ELABORACIÓN, NOTAS...) -> columnas nota1..N al inicio del df
        note_info = extract_note_candidates(sample_file_path, page_number=report_dict["page_number"])
        note_problems, note_warnings = check_notes(report_df, note_info)
        for w in note_warnings:
            logs.append(f"[WARN notas] {w}")
        if note_problems:
            if note_info.get("confidence") == "alta":
                return _fail(
                    "notes",
                    "Las notas al pie no coinciden con el documento: " + " | ".join(note_problems)
                    + f" || Notas detectadas debajo de la tabla, en orden: {note_info['notes']}"
                    + " (extráelas dinámicamente recorriendo las filas bajo la tabla; no las copies al código).",
                    logs,
                )
            for p in note_problems:
                logs.append(f"[WARN notas] {p} (detección de notas poco segura: no bloquea)")
        elif note_info.get("notes"):
            logs.append(f"[OK] Notas al pie coinciden con el documento ({len(note_info['notes'])}: nota1..nota{len(note_info['notes'])})")
        note_cols = set(note_columns(cols))

        title_info = extract_title_candidates(sample_file_path, page_number=report_dict["page_number"])
        if title_info.get("candidates"):
            nv_values = set()
            for c in [c for c in cols[:-2] if c not in note_cols]:
                nv_values.update(str(v) for v in report_df[c].dropna().unique()[:300])
            title_problems, title_warnings = check_titles(report_dict["titles"], title_info, nv_values)
            for w in title_warnings:
                logs.append(f"[WARN títulos] {w}")
            if title_problems:
                return _fail(
                    "titles",
                    "Los títulos no coinciden con el encabezado del documento: " + " | ".join(title_problems)
                    + f" || Textos de encabezado detectados en el documento, en orden: {title_info['candidates']}"
                    + " (extráelos dinámicamente; no los copies al código).",
                    logs,
                )
            logs.append(f"[OK] Títulos coinciden con el encabezado del documento ({len(report_dict['titles'])})")
        else:
            logs.append(f"[WARN] No se pudieron detectar los títulos del documento ({title_info.get('source')}); no se validan.")

        try:
            preview = json.loads(report_df.head(10).to_json(orient="records", date_format="iso", force_ascii=False))
        except Exception:
            preview = []

        try:
            verify_values(data_df=report_df)
        except Exception as exc:
            numeric_col = "valor" if "valor" in cols else cols[-1]
            bad = report_df[numeric_col].dropna().astype(str).head(0)
            try:
                cleaned = report_df[numeric_col].dropna().astype(str).str.replace(r"\s+", "", regex=True).apply(
                    lambda x: re.sub(r"[.(),%]", "", x).replace("-", "0")
                )
                bad = report_df[numeric_col].dropna()[pd.to_numeric(cleaned, errors="coerce").isna()].head(8)
            except Exception:
                pass
            return _fail("verify_values", f"{exc} Ejemplos inválidos: {bad.tolist()}", logs, sample_rows=preview)
        logs.append("[OK] verify_values: la columna 'valor' es numérica")

        # Los valores deben salir del documento (PDF/CSV): detecta separador decimal mal aplicado,
        # dígitos partidos sin limpiar o columnas corridas (ej. tomar la flecha o el % de otra columna).
        if os.path.splitext(sample_file_path)[1].lower() in (".pdf", ".csv", ".txt"):
            try:
                from core.document_profile import document_numbers, check_values_against_document

                doc_numbers, doc_dec = document_numbers(sample_file_path)
                numeric_col = "valor" if "valor" in cols else cols[-1]
                values_problem = check_values_against_document(
                    pd.to_numeric(report_df[numeric_col], errors="coerce").dropna().tolist(), doc_numbers, doc_dec
                )
            except Exception as exc:
                values_problem = None
                logs.append(f"[WARN] No se pudieron comparar los valores con el documento: {exc}")
            if values_problem:
                return _fail("values_match", "Los valores no coinciden con el documento: " + values_problem, logs, sample_rows=preview)
            logs.append("[OK] Los valores coinciden con los números del documento")

        if cols[-1] != "valor":
            return _fail("column_order", f"'valor' debe ser la ÚLTIMA columna. Orden actual: {cols}", logs, sample_rows=preview)
        if cols[-2] != "fecha":
            return _fail("column_order", f"'fecha' debe ser la PENÚLTIMA columna. Orden actual: {cols}", logs, sample_rows=preview)

        try:
            pd.to_datetime(report_df["fecha"], errors="raise", format="%Y-%m-%d")
        except (ValueError, TypeError) as exc:
            ejemplos = report_df["fecha"].dropna().astype(str).unique()[:5].tolist()
            return _fail(
                "fecha_format",
                f"La columna 'fecha' debe tener formato YYYY-MM-DD como string. Error: {exc}. Ejemplos: {ejemplos}",
                logs,
                sample_rows=preview,
            )
        logs.append("[OK] 'fecha' en formato YYYY-MM-DD y en penúltima posición")

        str_ok = is_all_string_or_nan(dataframe=report_df)
        if str_ok is False:
            violating = [
                c for c in cols[:-1]
                if not report_df[c].apply(lambda x: isinstance(x, str) or pd.isna(x)).all()
            ]
            tipos = {c: sorted({type(v).__name__ for v in report_df[c].dropna()}) for c in violating}
            return _fail(
                "string_columns",
                f"Todas las columnas excepto 'valor' deben ser string o NaN. Columnas con otros tipos: {tipos}. "
                "Convierte fechas con .strftime('%Y-%m-%d') y niveles con str().",
                logs,
                sample_rows=preview,
            )
        logs.append("[OK] Columnas nv*/fecha son string o NaN")

        # Cada valor debe tener una clave única (nv1..nvN + fecha). Si dos valores distintos comparten
        # clave, el reporte pierde qué es cada uno (ej. la Variación % con la misma clave que el precio del viernes).
        key_cols = cols[:-1]
        dup_mask = report_df.duplicated(key_cols, keep=False)
        if dup_mask.any():
            dup_df = report_df[dup_mask]
            conflicting = dup_df.groupby(key_cols, dropna=False)["valor" if "valor" in cols else cols[-1]].nunique()
            conflicting = conflicting[conflicting > 1]
            if len(conflicting):
                example = dup_df.set_index(key_cols).loc[conflicting.index[0]].reset_index().head(3)
                msg = (
                    f"{len(conflicting)} combinaciones de {key_cols} tienen valores distintos (ej. {example.to_dict('records')}). "
                    "Cada serie necesita su propio valor de nivel: por ejemplo la columna de variación, acumulado o "
                    "total debe distinguirse en un nvX (no la pongas con la misma clave que el dato diario). "
                    "No elimines columnas de nivel que identifican la serie."
                )
                is_text_doc = os.path.splitext(sample_file_path)[1].lower() in (".pdf", ".csv", ".txt")
                if is_text_doc and len(conflicting) > max(3, 0.02 * report_df[key_cols].drop_duplicates().shape[0]):
                    return _fail("duplicate_keys", "Hay filas duplicadas: " + msg, logs, sample_rows=preview)
                logs.append(f"[WARN] Claves duplicadas: {msg}")
            else:
                logs.append(f"[WARN] {int(dup_mask.sum())} filas repetidas idénticas (misma clave y valor).")

        final_df = insert_metadata(dataframe=report_df.copy(), titles=report_dict["titles"], file_name=report_dict["file_name"])
        logs.append("[OK] insert_metadata aplicado")

        if not re.search(r"groupby|\.sum\(|sum\(", _method_source(code_str, robot_code, "validate_data_results")):
            logs.append(
                "[WARN estándar] validate_data_results() no suma ni agrupa nada: solo es correcto si el reporte "
                "no es aditivo (tasas, índices, %). Si tiene totales, debe reconciliarlos."
            )
        has_error = robot_instance.validate_data_results(dataframe=final_df, decimal_separator=decimal_separator)
        if has_error:
            return _fail(
                "validate_data_results",
                "validate_data_results() retornó True: las sumas/validaciones del reporte no cuadran "
                "(o la validación es incorrecta para un reporte no aditivo como tasas, índices o variaciones). "
                "Recuerda que recibe el DataFrame CON las columnas file/titulo1..N (y nota1..N si el documento trae notas) antes de nv1.",
                logs,
                sample_rows=preview,
            )
        logs.append("[OK] validate_data_results() retornó False (datos consistentes)")

        if static_problems:
            return _fail(
                "standards",
                "El robot funciona pero no cumple los estándares DATAX: " + " | ".join(static_problems),
                logs,
                sample_rows=preview,
                total_rows=len(report_df),
                columns=cols,
            )

        logs.append("[PASS] El robot pasa todas las aserciones de test_conversion.py")
        return {
            "success": True,
            "stage": "completed",
            "error": None,
            "logs": logs,
            "metadata": report_dict,
            "total_rows": len(report_df),
            "columns": cols,
            "sample_rows": preview,
        }

    except Exception as exc:
        tb_str = traceback.format_exc()
        return _fail("runtime", f"{type(exc).__name__}: {exc}\n\nTraceback:\n{tb_str}", logs)
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass


DOWNLOAD_REQUIRED_METHODS = {
    "Tipo I": ["get_file_url", "compare_files"],
    "Tipo II": ["verify_download", "compare_files"],
    "Tipo III": ["check_new_data"],
    "Tipo IV": ["get_data"],
}


def _normalize_download_type(download_type: str) -> str:
    """Acepta 'Tipo I', 'tipo ii', 'III', '4', etc. y devuelve la forma canónica 'Tipo X'."""
    dt = (download_type or "").upper().replace("TIPO", "").strip().split(" ")[0]
    aliases = {"I": "I", "1": "I", "II": "II", "2": "II", "III": "III", "3": "III", "IV": "IV", "4": "IV"}
    return f"Tipo {aliases.get(dt, 'I')}"


def validate_download_robot_structure(code_str: str, robot_code: str, download_type: str = "Tipo I") -> Dict[str, Any]:
    """Verifica que el código del robot de descarga tenga la estructura y métodos según su tipo."""
    _ensure_platform_mock_modules()
    logs: List[str] = []
    dtype = _normalize_download_type(download_type)

    static_problems = static_check_code(code_str, robot_code, "download")
    if static_problems and static_problems[0].startswith("SyntaxError"):
        return _fail("syntax", static_problems[0], logs)
    logs.append("[OK] Sintaxis válida")

    tmp_path = None
    try:
        robot_cls, tmp_path = _load_robot_class(code_str, robot_code, "dynamic_dl_robot")
        if not robot_cls:
            return _fail("class_lookup", f"No se encontró la clase '{robot_code}' ni el alias 'Robot'.", logs)
        logs.append("[OK] Import y clase encontrada")

        inst = robot_cls()
        required = DOWNLOAD_REQUIRED_METHODS[dtype]
        missing = [m for m in required if not callable(getattr(inst, m, None))]
        if missing:
            return _fail("methods", f"Al robot de {dtype} le faltan los métodos obligatorios: {missing}", logs)
        logs.append(f"[OK] Métodos de {dtype} presentes: {required}")

        if static_problems:
            return _fail("standards", "No cumple los estándares DATAX: " + " | ".join(static_problems), logs, methods=required)

        logs.append("[PASS] Estructura del robot de descarga válida (no se ejecutó la descarga real)")
        return {"success": True, "stage": "completed", "error": None, "logs": logs, "methods": required, "download_type": dtype}

    except Exception as exc:
        tb_str = traceback.format_exc()
        return _fail("runtime", f"{type(exc).__name__}: {exc}\n\nTraceback:\n{tb_str}", logs)
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass
