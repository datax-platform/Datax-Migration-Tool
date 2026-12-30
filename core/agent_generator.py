"""Generador de robots autónomos con IA (Gemini) basado en los estándares de .agents/"""

import os
import re
import requests
from typing import Dict, List, Optional, Tuple, Any

from core.config import DEFAULT_GEMINI_API_KEY
from core.token_tracker import extract_usage_from_response, record_token_usage
from core.agent_analyzer import get_available_gemini_models, RETIRED_GEMINI_MODELS


def inspect_sample_file(file_path: str, page_number: int = 1, target_sheet: str = "", decimal_separator: str = "") -> str:
    """Inspecciona quirurgicamente un archivo de muestra (Excel, PDF, CSV) con coordenadas exactas 1-based."""
    if not os.path.isfile(file_path):
        return f"El archivo '{file_path}' no existe en disco."

    ext = os.path.splitext(file_path)[1].lower()
    summary = [f"Archivo: {os.path.basename(file_path)} (extension: {ext})"]

    try:
        if ext in (".xlsx", ".xlsm"):
            import openpyxl
            from openpyxl.utils import get_column_letter

            wb = openpyxl.load_workbook(file_path, data_only=True)
            sheets = wb.sheetnames
            summary.append(f"Hojas disponibles ({len(sheets)}): {sheets}")

            ws = wb.active
            if target_sheet:
                for s_name in sheets:
                    if target_sheet.strip().lower() in s_name.lower():
                        ws = wb[s_name]
                        break
            elif 1 <= page_number <= len(sheets):
                ws = wb[sheets[page_number - 1]]

            summary.append(
                f"Hoja inspeccionada: '{ws.title}' (filas={ws.max_row}, columnas={ws.max_column}) "
                "— COORDENADAS 1-BASED PARA openpyxl ws.cell(row, col):"
            )

            col1_non_empty = any(
                ws.cell(r, 1).value is not None and str(ws.cell(r, 1).value).strip() != ""
                for r in range(1, min(ws.max_row + 1, 45))
            )
            # Detectar dinámicamente label_col, header_row y data_start_row
            detected_label_col = None
            detected_header_row = None
            detected_data_start_row = None
            for r in range(1, min(ws.max_row + 1, 30)):
                non_empty_cols = [
                    c for c in range(1, min(ws.max_column + 1, 25))
                    if ws.cell(r, c).value is not None and str(ws.cell(r, c).value).strip() != ""
                ]
                num_count = sum(
                    1 for c in non_empty_cols
                    if isinstance(ws.cell(r, c).value, (int, float))
                )
                str_count = len(non_empty_cols) - num_count
                if detected_header_row is None and str_count >= 3 and num_count == 0 and r >= 3:
                    detected_header_row = r
                if detected_data_start_row is None and num_count >= 2 and non_empty_cols:
                    detected_data_start_row = r
                    detected_label_col = non_empty_cols[0]

            summary.append("=== MAPA DE COORDENADAS EXACTAS DETECTADAS (1-BASED) ===")
            summary.append(f"- Hoja activa: '{ws.title}'")
            if detected_label_col:
                summary.append(
                    f"- Columna de etiquetas/cuentas (label_col): col {detected_label_col} ({get_column_letter(detected_label_col)})"
                )
            if detected_header_row:
                summary.append(f"- Fila de encabezados horizontales (header_row): Fila {detected_header_row}")
            if detected_data_start_row:
                summary.append(f"- Primera fila con datos numéricos: Fila {detected_data_start_row}")
            if not col1_non_empty:
                summary.append("ALERTA ESTRUCTURAL: La columna 1 (A) está VACÍA. NO leas ws.cell(row, 1); usa label_col real.")

            max_r = min(ws.max_row, 40)
            max_c = min(ws.max_column, 20)
            header_limit = (detected_data_start_row + 2) if detected_data_start_row else 12
            data_samples_shown = 0

            for r in range(1, max_r + 1):
                cells_desc = []
                is_pivot_row = False
                for c in range(1, max_c + 1):
                    cell = ws.cell(r, c)
                    val = cell.value
                    if val is None or str(val).strip() == "":
                        continue
                    col_letter = get_column_letter(c)
                    flags = []
                    if cell.font and cell.font.bold:
                        flags.append("BOLD")
                        is_pivot_row = True
                    if cell.alignment and cell.alignment.indent:
                        flags.append(f"indent={cell.alignment.indent}")
                    val_str = str(val).strip()
                    if c == detected_label_col and any(
                        kw in val_str.upper() for kw in ("TOTAL", "SUBTOTAL", "SISTEMA", "FUENTE", "NOTA", "PYME", "COOPERATIVA")
                    ):
                        is_pivot_row = True
                    flag_str = f" [{' '.join(flags)}]" if flags else ""
                    if isinstance(val, float):
                        val_repr = f"{val:.4f}"
                    else:
                        val_repr = repr(val_str[:60])
                    cells_desc.append(f"col {c} ({col_letter}){flag_str}: {val_repr}")

                if not cells_desc:
                    continue

                is_header_zone = r <= header_limit or (detected_header_row and r == detected_header_row)
                if is_header_zone or is_pivot_row or r >= ws.max_row - 1:
                    # En encabezados mostrar todas las columnas; en filas de datos resumir columnas intermedias si hay muchas
                    if not is_header_zone and len(cells_desc) > 7:
                        shown_cells = cells_desc[:4] + ["..."] + cells_desc[-2:]
                    else:
                        shown_cells = cells_desc[:14]
                    summary.append(f"  Fila {r:2d}: " + " | ".join(shown_cells))
                elif data_samples_shown < 2:
                    data_samples_shown += 1
                    shown_cells = cells_desc[:4] + ["..."] + cells_desc[-2:] if len(cells_desc) > 7 else cells_desc[:8]
                    summary.append(f"  Fila {r:2d}: " + " | ".join(shown_cells))

            # Si hay otras hojas en el libro, mostrar un resumen compacto de cada una para que la IA elija la pestaña correcta
            if len(sheets) > 1:
                summary.append("\nResumen de OTRAS pestañas del mismo Excel (por si este reporte corresponde a otra hoja):")
                for s_idx, s_name in enumerate(sheets, 1):
                    if s_name == ws.title:
                        continue
                    other_ws = wb[s_name]
                    summary.append(f"  -- Pestaña #{s_idx}: '{s_name}' (filas={other_ws.max_row}, cols={other_ws.max_column}) --")
                    shown = 0
                    for r in range(1, min(other_ws.max_row + 1, 16)):
                        row_items = []
                        for c in range(1, min(other_ws.max_column + 1, 8)):
                            v = other_ws.cell(r, c).value
                            if v is not None and str(v).strip() != "":
                                row_items.append(f"col {c} ({get_column_letter(c)}): {repr(str(v).strip()[:45])}")
                        if row_items:
                            summary.append(f"    Fila {r:2d}: " + " | ".join(row_items[:5]))
                            shown += 1
                            if shown >= 5:
                                break

        elif ext == ".xls":
            import pandas as pd
            xl = pd.ExcelFile(file_path)
            summary.append(f"Hojas disponibles: {xl.sheet_names}")
            sheet_to_read = xl.sheet_names[page_number - 1] if 1 <= page_number <= len(xl.sheet_names) else 0
            df_preview = pd.read_excel(file_path, sheet_name=sheet_to_read, nrows=35, header=None)
            summary.append(f"Dimensiones (pandas 0-based -> sumar +1 en openpyxl): {df_preview.shape[0]}x{df_preview.shape[1]}")
            for idx, r in df_preview.iterrows():
                cells_desc = [
                    f"col_idx {c_idx}: {repr(str(val).strip()[:60])}"
                    for c_idx, val in enumerate(r.tolist())
                    if pd.notna(val) and str(val).strip() != ""
                ]
                if cells_desc:
                    summary.append(f"  row_idx {idx:2d}: " + " | ".join(cells_desc[:14]))

        elif ext == ".pdf":
            import pdfplumber
            with pdfplumber.open(file_path) as pdf:
                total_pages = len(pdf.pages)
                summary.append(f"Total paginas PDF: {total_pages}")
                page_idx = page_number - 1 if 0 <= (page_number - 1) < total_pages else 0
                page = pdf.pages[page_idx]
                text = page.extract_text() or ""
                summary.append(f"Texto extraido (pagina {page_idx + 1}, primeros 2500 caracteres):")
                summary.append(text[:2500])
            try:
                from core.document_profile import describe_pdf_structure

                summary.extend(describe_pdf_structure(file_path, page_idx + 1, decimal_separator))
            except Exception as exc:
                summary.append(f"(No se pudo analizar la tabla del PDF: {exc})")

        elif ext == ".csv":
            import pandas as pd
            df = pd.read_csv(file_path, nrows=15)
            summary.append(f"Columnas: {list(df.columns)}")
            summary.append(df.to_string(index=False))

        else:
            summary.append(f"Formato '{ext}' no reconocido para pre-inspeccion.")

    except Exception as exc:
        summary.append(f"Error durante la inspeccion del archivo: {exc}")

    # Títulos detectados (mismo algoritmo que usa el validador)
    try:
        from core.title_detection import extract_title_candidates

        sheet = None
        if ext in (".xlsx", ".xlsm", ".xls") and target_sheet:
            sheet = next((n for n in (sheets if "sheets" in locals() else []) if target_sheet.strip().lower() in n.lower()), None)
        tinfo = extract_title_candidates(file_path, page_number=page_number or 1, sheet_name=sheet)
        if tinfo.get("candidates"):
            summary.append("\n=== TÍTULOS DEL DOCUMENTO (textos encima de la tabla) -> metadata['titles'], en este orden ===")
            for i, t in enumerate(tinfo["candidates"], 1):
                tag = "  [UNIDAD: título propio]" if t in tinfo.get("units", []) else ""
                summary.append(f"  titulo{i}: {t!r}{tag}")
            if tinfo.get("header_values"):
                summary.append(
                    f"  NO son títulos (fila de encabezados de columnas): {tinfo['header_values'][:12]}"
                )
    except Exception:
        pass

    # Notas al pie detectadas (mismo algoritmo que usa el validador)
    try:
        from core.title_detection import extract_note_candidates

        ninfo = extract_note_candidates(file_path, page_number=page_number or 1, sheet_name=sheet if "sheet" in locals() else None)
        if ninfo.get("notes"):
            seguro = "" if ninfo.get("confidence") == "alta" else "  (detección poco segura: confirma que sean notas y no datos)"
            summary.append(
                "\n=== NOTAS DEL DOCUMENTO (textos DEBAJO de la tabla) -> columnas nota1..notaN al INICIO de df_melted, en este orden ==="
                + seguro
            )
            for i, n in enumerate(ninfo["notes"], 1):
                summary.append(f"  nota{i}: {n!r}")
        else:
            summary.append("\n=== NOTAS DEL DOCUMENTO: no se detectaron textos debajo de la tabla (no agregues columnas nota*) ===")
    except Exception:
        pass

    return chr(10).join(summary)


def load_datax_skill(skill_name: str, workspace_dir: str = "") -> str:
    """Carga las instrucciones completas de una skill desde .agents/skills/<skill_name>/SKILL.md."""
    if not workspace_dir:
        workspace_dir = os.path.dirname(os.path.dirname(__file__))
    path = os.path.join(workspace_dir, ".agents", "skills", skill_name, "SKILL.md")
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return f.read()
        except Exception:
            pass
    return ""


def load_datax_rules(workspace_dir: str = "") -> str:
    """Carga el texto de las reglas oficiales de .agents/rules/datax_standards.md."""
    if not workspace_dir:
        workspace_dir = os.path.dirname(os.path.dirname(__file__))
    rules_path = os.path.join(workspace_dir, ".agents", "rules", "datax_standards.md")
    if os.path.isfile(rules_path):
        try:
            with open(rules_path, "r", encoding="utf-8") as f:
                return f.read()
        except Exception:
            pass
    return ""


def load_doc(doc_name: str, workspace_dir: str = "") -> str:
    """Carga una guía de la carpeta docs/."""
    if not workspace_dir:
        workspace_dir = os.path.dirname(os.path.dirname(__file__))
    path = os.path.join(workspace_dir, "docs", doc_name)
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return f.read()
        except Exception:
            pass
    return ""


def load_prompt_digest(kind: str, sections: List[str], workspace_dir: str = "") -> str:
    """Carga solo las secciones pedidas de .agents/rules/prompt_digest_<kind>.md.

    El archivo se divide con marcadores <!-- section: nombre -->. La sección 'core' siempre se incluye.
    """
    if not workspace_dir:
        workspace_dir = os.path.dirname(os.path.dirname(__file__))
    path = os.path.join(workspace_dir, ".agents", "rules", f"prompt_digest_{kind}.md")
    if not os.path.isfile(path):
        return ""
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    blocks: Dict[str, str] = {}
    for chunk in re.split(r"<!--\s*section:\s*", text)[1:]:
        name, _, body = chunk.partition("-->")
        blocks[name.strip()] = body.strip()
    wanted = ["core"] + [sname for sname in sections if sname != "core"]
    return "\n\n".join(blocks[sname] for sname in wanted if sname in blocks)


def detect_conversion_sections(sample_inspection: str, report_name: str = "", extra_instructions: str = "", is_pdf: bool = False) -> List[str]:
    """Elige qué secciones especiales del digest de conversión aplican a este reporte."""
    text = " ".join([sample_inspection or "", report_name or "", extra_instructions or ""])
    low = text.lower()
    sections: List[str] = []
    if is_pdf:
        sections.append("pdf")
        if "subasta" in low:
            sections.append("subastas_pdf")
    if re.search(r"\b(MN|ME|UFV|MV)\b", text) or "consolidado" in low.replace(" ", ""):
        sections.append("monedas")
    if "acumulad" in low or re.search(r"var\.?\s*%", low):
        sections.append("multianual")
    if re.search(r"(^|[\s'\"(])(I|II|III|IV|V|VI|VII|VIII|IX|X)\.\s", text):
        sections.append("romanos")
    if "resumen de operaciones" in low or "resumen" in low:
        sections.append("resumen")
    if any(k in low for k in ("país", "pais", "remesa", "comercio exterior")):
        sections.append("matriz_pais")
    return sections


def load_example(example_subfolder: str, workspace_dir: str = "") -> str:
    """Carga el código de un robot de ejemplo oficial desde examples/<subfolder>/robot.py."""
    if not workspace_dir:
        workspace_dir = os.path.dirname(os.path.dirname(__file__))
    path = os.path.join(workspace_dir, "examples", example_subfolder, "robot.py")
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return f.read()
        except Exception:
            pass
    return ""


# Contrato exacto de test_conversion.py: se inyecta en generación y en corrección
# para que la IA escriba código que pase el test oficial a la primera.
TEST_CONVERSION_CONTRACT = """
CONTRATO EXACTO DEL TEST OFICIAL (models/conversion/tests/test_conversion.py de V2) - el robot DEBE pasar TODAS estas aserciones en este orden:
1. report_dict, report_df = Robot().extraction(file_path=..., key_words=report.key_words, template_path=report.converted_report_path, page_number=report.page_number)
   -> Los argumentos salen de la tabla `report` de platform_db, NO de valores por defecto:
      key_words puede ser None; page_number puede ser 0 o None; template_path es una ruta .sqlite que puede no existir localmente.
   -> extraction DEBE aceptar template_path (aunque no lo use) y funcionar con key_words=None.
2. report_dict es dict con EXACTAMENTE las llaves {'file_name', 'titles', 'page_number'} (ni una más, ni una menos).
   - file_name: str no vacío (os.path.basename(file_path)).
   - titles: list de strings = los textos encima de la tabla, cada uno por separado (la unidad "(En miles de ...)" es un
     título propio; la fila de encabezados de columnas NO es título). El validador de la herramienta lo comprueba.
   - page_number: int > 0. NO uses int(page_number) a ciegas (si llega 0 falla el test): devuelve el número 1-based de la
     hoja o página realmente procesada (ej. wb.sheetnames.index(sheet_name) + 1).
3. report_df es pandas.DataFrame NO vacío y con MÁS de 2 columnas.
4. verify_values(report_df): la columna 'valor' solo puede contener números (o NaN). Nada de textos como 'n.d.', '-', '', '...'.
   -> Convierte con to_numeric_datax(df['valor'], decimal_separator=...) y elimina filas con valor NaN si no aportan.
5. report_df.columns[-2] == 'fecha'  y  report_df.columns[-1] == 'valor'  (orden: [nota1..notaN,] nv1, nv2, ..., nvN, fecha, valor).
   NOTAS AL PIE: si el documento trae textos DEBAJO de la tabla (FUENTE, ELABORACIÓN, NOTAS, aclaraciones "(1) ...", "p Información
   preliminar."), cada fila/línea es una nota y va como columna constante nota1..notaN, las PRIMERAS del DataFrame (antes de nv1).
   Formato: "ETIQUETA" + ": valor" -> "ETIQUETA: valor" (ej. "FUENTE: Banco Central de Bolivia"); la etiqueta "NOTAS" se omite
   ("NOTAS" + ": p Información preliminar." -> "p Información preliminar."); una continuación ": texto" -> "texto".
   Extráelas recorriendo las filas debajo de la última fila de datos; nunca las escribas a mano. Sin notas -> sin columnas nota*.
6. pd.to_datetime(report_df['fecha'], format='%Y-%m-%d') no debe fallar -> 'fecha' como STRING 'YYYY-MM-DD' (sin '-' ni textos sueltos).
7. is_all_string_or_nan(report_df): TODAS las columnas excepto la última ('valor') deben ser str o NaN.
   -> NUNCA dejar pd.Timestamp/datetime en 'fecha' (usar .strftime('%Y-%m-%d')).
   -> NUNCA dejar int/float en columnas nv (ej. años 2025 -> '2025'; códigos numéricos -> str). Usa None/NaN para niveles vacíos, no ''.
8. final_df = insert_metadata(report_df, titles, file_name)  -> agrega al INICIO las columnas 'file', 'titulo1'..'tituloN'
   (orden final: file, titulo1..N, nota1..N, nv1..nvN, fecha, valor).
9. robot.validate_data_results(dataframe=final_df, decimal_separator=report.decimal_separator) debe retornar False.
   -> Antes, el test llama a self.robot.text_match(...) heredado de Conversion_Base: NO lo redefinas.
   -> validate_data_results recibe el DataFrame CON las columnas file/titulo*/nota*; filtra por columnas nv*/fecha/valor por NOMBRE, nunca por posición.
   -> Retorna True SOLO si hay una discrepancia real. Para tasas, índices, porcentajes o variaciones (no aditivos) NO sumes componentes: solo valida no vacío, numérico y sin NaN.
"""


def parse_instruction_params(extra_instructions: str) -> Dict[str, Any]:
    """Lee los metadatos de Taiga que el frontend escribe en el texto de instrucciones (clave: valor)."""
    params: Dict[str, Any] = {
        "report_name": "", "main_url": "", "download_type": "Tipo I", "updated_to": "2024-01-01",
        "page_number": 1, "decimal_separator": ",", "key_words": "", "target_sheet": "",
    }
    for line in (extra_instructions or "").splitlines():
        l_str = line.strip().lstrip("-*• ").strip()
        l_low = l_str.lower()
        if ":" not in l_str:
            continue
        value = l_str.split(":", 1)[1].strip()
        if l_low.startswith(("reporte:", "nombre:")):
            params["report_name"] = value
        elif l_low.startswith("url:"):
            params["main_url"] = value
        elif l_low.startswith(("página:", "pagina:", "page:")):
            digits = re.sub(r"\D", "", value)
            if digits:
                params["page_number"] = int(digits)
        elif l_low.startswith("separador decimal:"):
            params["decimal_separator"] = value or ","
        elif l_low.startswith("palabras clave:"):
            params["key_words"] = value
        elif l_low.startswith(("tipo:", "tipo de descarga:")):
            params["download_type"] = value
        elif l_low.startswith("hoja:"):
            params["target_sheet"] = value
        elif l_low.startswith(("updated_to:", "fecha:")):
            params["updated_to"] = value
    return params


class AgentGenerator:
    """Motor de IA para generación y corrección de robots DataX."""

    def __init__(self, api_key: str = DEFAULT_GEMINI_API_KEY):
        self.api_key = api_key
        self.last_token_usage: Optional[Dict[str, Any]] = None
        self.last_finish_reason: str = ""
        self.last_digest_sections: List[str] = []
        # Callback opcional (msg, level) para mostrar el progreso en los logs en vivo
        self.on_log = None
        # Modelos de respaldo si ListModels no responde
        self.fallback_models = [
            ("v1beta", "gemini-3.8-flash"),
            ("v1beta", "gemini-3.5-flash"),
            ("v1beta", "gemini-flash-latest"),
            ("v1beta", "gemini-3-flash-preview"),
            ("v1beta", "gemini-flash-lite-latest"),
            ("v1beta", "gemini-2.5-flash"),
        ]

    # Presupuesto de tiempo: el frontend espera hasta 10 min, pero una sola
    # generación no debería pasar de ~4 min aunque Gemini esté lento.
    CALL_DEADLINE_SECONDS = 240
    PER_MODEL_TIMEOUT_SECONDS = 150
    # Los 503/404 fallan en <1 s, así que se pueden probar varios modelos;
    # el límite real lo pone CALL_DEADLINE_SECONDS.
    MAX_MODELS_TO_TRY = 10
    RETRY_WAIT_SECONDS = (6, 15)  # espera antes de cada nueva ronda con los modelos saturados

    def _log(self, msg: str, level: str = "info"):
        if self.on_log:
            try:
                self.on_log(msg, level)
            except Exception:
                pass

    def _call_gemini(self, prompt: str, system_instruction: str = "") -> Tuple[bool, str]:
        """Envía un prompt a Gemini con descubrimiento dinámico de modelos y tolerancia a 503/429/404."""
        import time

        if not self.api_key:
            return False, "GEMINI_API_KEY no está configurada en .env"

        candidate_models = get_available_gemini_models(self.api_key) or self.fallback_models
        candidate_models = [(v, m) for v, m in candidate_models if m not in RETIRED_GEMINI_MODELS]
        candidate_models = candidate_models[: self.MAX_MODELS_TO_TRY]
        errors = []
        truncated: Optional[Tuple[str, str]] = None  # (modelo, texto) por si todos truncan
        t0 = time.monotonic()

        generation_base: Dict[str, Any] = {
            "temperature": 0.2,
            # Gemini 2.5 cuenta el "thinking" dentro de este límite.
            "maxOutputTokens": 24576,
        }
        headers = {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}

        # Ronda 1: todos los modelos. Rondas siguientes: solo los que estaban
        # saturados (503/429/500), tras una espera, mientras quede tiempo.
        pending = list(candidate_models)
        rounds = [0] + list(self.RETRY_WAIT_SECONDS)
        for round_idx, wait in enumerate(rounds):
            if not pending:
                break
            if wait:
                remaining = self.CALL_DEADLINE_SECONDS - (time.monotonic() - t0)
                if remaining < wait + 30:
                    break
                names = ", ".join(m for _, m in pending)
                self._log(f"[Gemini] Modelos saturados ({names}); reintentando en {wait} s...", "warning")
                time.sleep(wait)
            overloaded = []

            for ver, model in pending:
                remaining = self.CALL_DEADLINE_SECONDS - (time.monotonic() - t0)
                if remaining < 20:
                    errors.append("tiempo total agotado")
                    overloaded = []
                    break

                generation_config = dict(generation_base)
                if "2.5" in model:
                    # Acotar el razonamiento: sin esto 2.5-flash puede pensar minutos.
                    generation_config["thinkingConfig"] = {"thinkingBudget": 6144}
                payload: Dict[str, Any] = {
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": generation_config,
                }
                if system_instruction:
                    payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}

                url = f"https://generativelanguage.googleapis.com/{ver}/models/{model}:generateContent"
                timeout = min(self.PER_MODEL_TIMEOUT_SECONDS, remaining)
                tag = f" (reintento {round_idx})" if round_idx else ""
                self._log(f"[Gemini] Consultando {model}{tag} (máx {int(timeout)} s)...")
                t_model = time.monotonic()
                try:
                    res = requests.post(url, json=payload, headers=headers, timeout=timeout)
                except requests.exceptions.Timeout:
                    self._log(f"[Gemini] {model} no respondió en {int(timeout)} s; probando otro modelo.", "warning")
                    errors.append(f"{model}: timeout {int(timeout)} s")
                    continue
                except Exception as exc:
                    errors.append(f"{model}: {type(exc).__name__}")
                    overloaded.append((ver, model))
                    continue

                elapsed = time.monotonic() - t_model
                code = res.status_code
                if code == 200:
                    data = res.json()
                    candidates = data.get("candidates", [])
                    if not candidates:
                        errors.append(f"{model}: sin candidatos")
                        continue
                    self.last_token_usage = extract_usage_from_response(data, model=model)
                    parts = candidates[0].get("content", {}).get("parts", []) or []
                    # Ignorar las partes de razonamiento (thought) y unir el texto real
                    text_resp = "".join(pt.get("text", "") for pt in parts if not pt.get("thought"))
                    self.last_finish_reason = candidates[0].get("finishReason", "")
                    if self.last_finish_reason == "MAX_TOKENS":
                        self._log(f"[Gemini] {model} respondió truncado en {elapsed:.0f} s; probando otro modelo.", "warning")
                        errors.append(f"{model}: respuesta truncada (MAX_TOKENS)")
                        if text_resp.strip():
                            truncated = (model, text_resp)
                        continue
                    if not text_resp.strip():
                        errors.append(f"{model}: respuesta vacía")
                        continue
                    self._log(f"[Gemini] {model} respondió en {elapsed:.0f} s.")
                    return True, text_resp

                if code == 404:
                    # Modelo retirado o inexistente para esta clave: no volver a usarlo.
                    RETIRED_GEMINI_MODELS.add(model)
                    self._log(f"[Gemini] {model} ya no está disponible (404); se descarta.", "warning")
                    errors.append(f"{model}: 404 retirado")
                elif code in (429, 500, 503):
                    reason = "sin cuota por ahora" if code == 429 else "sobrecargado"
                    self._log(f"[Gemini] {model} {reason} ({code}); probando otro modelo.", "warning")
                    errors.append(f"{model}: {code}")
                    overloaded.append((ver, model))
                elif code in (401, 403):
                    return False, f"Gemini rechazó la API key ({code}). Revisa GEMINI_API_KEY en .env."
                elif code == 400:
                    self._log(f"[Gemini] {model} rechazó la petición (400); probando otro modelo.", "warning")
                    errors.append(f"{model}: 400 {res.text[:120]}")
                else:
                    return False, f"Error {code} de Gemini ({model}): {res.text[:200]}"
                time.sleep(0.3)

            pending = overloaded

        if truncated:
            # Mejor un código incompleto que el test pueda reportar (y el bucle corregir) que nada.
            self._log(f"[Gemini] Usando la respuesta truncada de {truncated[0]}.", "warning")
            return True, truncated[1]
        hint = ""
        if any(e.endswith(": 503") or e.endswith(": 429") for e in errors):
            hint = " Los servidores de Gemini están saturados ahora mismo; vuelve a intentar en unos minutos."
        return False, f"No se pudo completar la llamada con ningún modelo ({'; '.join(errors[:6])}).{hint}"

    @staticmethod
    def _clean_code_block(text: str) -> str:
        """Extrae el bloque de código python limpio."""
        match = re.search(r"```python\s*(.*?)\s*```", text, re.DOTALL)
        if match:
            return match.group(1).strip()
        match_generic = re.search(r"```\s*(.*?)\s*```", text, re.DOTALL)
        if match_generic:
            return match_generic.group(1).strip()
        # Bloque abierto sin cerrar (respuesta cortada): quitar la cerca inicial
        return re.sub(r"^\s*```(?:python)?\s*", "", text).strip()

    def generate_conversion_robot(
        self,
        robot_code: str,
        report_name: str,
        page_number: int = 1,
        decimal_separator: str = ",",
        key_words: str = "",
        sample_inspection: str = "",
        target_sheet: str = "",
        rules_text: str = "",
        extra_instructions: str = "",
        workspace_dir: str = ""
    ) -> Tuple[bool, str]:
        """Genera el código de un robot de conversión cumpliendo la Regla Estricta de 2 Métodos y estándares oficiales."""
        system_prompt = (
            "Eres el Ingeniero de Datos Senior y Tutor de DATAX Platform. "
            "Tu tarea es generar el archivo robot.py para un robot de CONVERSIÓN de datos financieros. "
            "Debes cumplir ESTRICTAMENTE con los estándares oficiales de DATAX:\n"
            "1. IMPORTS Y BASE CLASS OBLIGATORIA (ESTÁNDAR ESTRICTO DE DATAX PLATFORM):\n"
            "   from models.conversion.Conversion_Base import Conversion_Base\n"
            "   from models.conversion.tools.conversion_tools import to_numeric_datax\n"
            "   # REGLA CRITICA: to_numeric_datax(serie: pd.Series, decimal_separator: str) -> pd.Series. NUNCA llamar to_numeric_datax(raw_val) celda por celda.\n"
            f"   # Aplicalo vectorizado: df_melted['valor'] = to_numeric_datax(df_melted['valor'], decimal_separator='{decimal_separator}')  (NO uses la variable `decimal_separator` dentro de extraction() porque no es parámetro de extraction!).\n"
            "   # REGLA ESTRICTA: NO uses bloques try/except en las importaciones. NO importes desde conversion_tools suelto. Usa directamente models.conversion.\n\n"
            "2. CLASE Y REGLA ESTRICTA DE 2 MÉTODOS:\n"
            f"   class {robot_code}(Conversion_Base):\n"
            "       def extraction(self, file_path: str, key_words: str, template_path: str = '', page_number: int = 1, format: str = '%Y-%m-%d') -> tuple:\n"
            "       def validate_data_results(self, dataframe: pd.DataFrame, decimal_separator: str = ',', TOLERANCE: float = 6.0) -> bool:\n\n"
            "3. PROHIBIDO crear __init__ o métodos auxiliares en self. Funciones auxiliares específicas van anidadas dentro de extraction().\n"
            "4. PROHIBIDO hardcodear listas de nombres de cuentas o rubros contables. Usa celdas pivote, indentaciones, sangrías o signos aritméticos.\n"
            "   - REGLA DE COORDENADAS EXACTAS: IGNORA los números de fila/columna del archivo de ejemplo (`header_row = 6`, `ws.cell(row, 1)`, `ws.cell(2, 1)`). USA OBLIGATORIAMENTE el 'MAPA DE COORDENADAS EXACTAS DETECTADAS (1-BASED)' de la muestra actual (`label_col`, `header_row`, etc.) o localiza dinámicamente `label_col` buscando la primera columna con texto en las filas de datos (NUNCA hardcodees `ws.cell(r, 1)`).\n"
            "   - SELECCIÓN DE PESTAÑA EN EXCEL MULTI-HOJA: Si el Excel tiene varias hojas, compara el nombre del reporte, el Convert Image de Taiga y los títulos de cada pestaña para identificar qué hoja única corresponde a este robot. Procesa ÚNICAMENTE esa pestaña (usando su nombre exacto o `page_number` 1-based si coincide); NUNCA mezcles pestañas que pertenecen a otros reportes.\n"
            "   - DEFENSA CONTRA DATAFRAME VACÍO: Construye df_melted asegurando las columnas esperadas antes de hacer dropna() para nunca lanzar KeyError.\n"
            "5. extraction() retorna (metadata_dict, df_melted) donde:\n"
            "   - metadata_dict DEBE contener única y exactamente estas 3 llaves obligatorias:\n"
            "       'file_name': os.path.basename(file_path),\n"
            "       'titles': [titulo1, titulo2, ...],  # Extraer TODOS los encabezados superiores del archivo (título principal, fecha de corte/subtítulo, tipo de cambio, unidad monetaria ej. '(En miles de bolivianos)'). NUNCA usar el código del robot ni omitir subtítulos/unidades.\n"
            "       'page_number': int(page_number)\n"
            "   - df_melted contiene las columnas limpias des-pivotadas: [nota1..notaN (si el documento trae notas al pie), nv1, nv2, ..., fecha, valor].\n"
            "   - NOTAS AL PIE: los textos DEBAJO de la tabla (FUENTE, ELABORACIÓN, NOTAS, '(1) ...') van como columnas constantes nota1..notaN al INICIO de df_melted, una por fila del documento, en orden. 'FUENTE' + ': x' -> 'FUENTE: x'; la etiqueta 'NOTAS' se omite. Extráelas dinámicamente (no las quemes) y NO las uses como filas de datos.\n"
            "   - REGLA DINÁMICA DE JERARQUÍAS (nv1 a nvN segun .agents): La cantidad de niveles es flexible y adaptativa según la estructura del reporte:\n"
            "       * Si las instrucciones incluyen un 'EJEMPLO OFICIAL DE NIVELES (Convert Image)' de Taiga, el DataFrame (df_melted) DEBE reproducir fielmente la cantidad y mapeo de niveles definidos en ese modelo particular (si el modelo pide nv1..nv3, nv1..nv4, nv1..nv5 o nv1..nv6, respetar exactamente esa estructura).\n"
            "       * Si no hay Convert Image, deducir los niveles según la regla de colores de DATAX (.agents/rules/datax_standards.md): nv1=Raíz/Total, nv2=Sector/Agrupador, nv3=Subsector/Entidad, nv4=Instrumento/Detalle, nv5=Sub-instrumento o primer agrupador horizontal, nv6=Moneda o segundo agrupador horizontal.\n"
            "   - FILTRADO ESTRICTO DE FILAS BASURA: Descartar filas con 'Unnamed:', nombres de columnas o encabezados técnicos (ej: 'Departamento/ Ciudad', 'Entidad'). NUNCA permitir que 'Unnamed: 0' aparezca en los datos extraídos.\n"
            "   - AGREGACIÓN / CONTEO: Si el archivo es un registro detallado de puntos/sucursales y el ejemplo de Taiga muestra 'valor' numérico como conteo, aplicar agrupación: df.groupby(['nv1', 'nv2', 'nv3', 'nv4', 'fecha']).size().reset_index(name='valor').\n"
            "   - NO llamar a insert_metadata() dentro de extraction() porque el orquestador y test_conversion.py lo invocan sobre el resultado.\n"
            "6. validate_data_results() retorna False cuando los datos son válidos y consistentes, y True si hay error.\n"
            f"7. Al final del archivo incluir alias: Robot = {robot_code}.\n"
            "8. Responder ÚNICAMENTE con el bloque de código Python limpio dentro de ```python ... ```."
        )

        # Cargar guía y ejemplo de referencia oficial
        is_pdf = ".pdf" in (sample_inspection or "").lower() or (key_words or "").lower().endswith(".pdf")
        example_subfolder = "conversion_pdf" if is_pdf else "conversion_excel"
        example_code = load_example(example_subfolder)
        digest_sections = detect_conversion_sections(sample_inspection, report_name, extra_instructions, is_pdf)
        self.last_digest_sections = ["core"] + digest_sections
        rules_digest = load_prompt_digest("conversion", digest_sections, workspace_dir)
        if not rules_digest:
            # Respaldo si falta el digest: documentos originales recortados
            rules_digest = (load_datax_skill("crear-robot-conversion", workspace_dir)[:6000]
                            + "\n\n" + (rules_text or load_datax_rules(workspace_dir))[:6000])

        user_prompt = f"""
Genera el código completo de robot.py para el siguiente reporte de Conversión:
- Código de reporte: {robot_code}
- Nombre del reporte: {report_name}
- Página sugerida: {page_number}
- Hoja objetivo: {target_sheet or 'Analizar la muestra adjunta para identificar la hoja correcta'}
- Separador decimal: {decimal_separator}
- Palabras clave: {key_words}

Estructura / Muestra quirúrgica del archivo:
{sample_inspection or 'No se proporcionó muestra previa. Genera la estructura basada en los estándares con openpyxl/pandas.'}

ORIENTACIÓN DE LA TABLA: revisa si la muestra es HORIZONTAL (fechas en columnas de encabezado, conceptos en filas)
o VERTICAL (fechas en filas). Si es horizontal, itera las columnas de fechas (último día de cada mes) y des-pivota a [nv..., fecha, valor].

{TEST_CONVERSION_CONTRACT}

ESPECIFICACIONES ADICIONALES Y MODELO OFICIAL DE NIVELES DE TAIGA (MÁXIMA PRIORIDAD):
{extra_instructions or 'No se especificaron instrucciones adicionales.'}

EJEMPLO OFICIAL DE REFERENCIA COMPLETO ({example_subfolder}) - usa su ESTRUCTURA, no sus coordenadas:
```python
{example_code[:8000] if example_code else '# Usar arquitectura oficial de 2 métodos'}
```

{rules_digest}

PRIORIDAD ANTE CONTRADICCIONES: (1) Contrato del test oficial, (2) Convert Image / instrucciones de Taiga,
(3) reglas DATAX de arriba, (4) ejemplo de referencia.
"""
        ok, res = self._call_gemini(user_prompt, system_instruction=system_prompt)
        if ok:
            clean_code = self._clean_code_block(res)
            # Evitar NameError si el modelo escribió decimal_separator=decimal_separator dentro de extraction()
            clean_code = re.sub(
                r"decimal_separator\s*=\s*decimal_separator\b",
                f"decimal_separator={decimal_separator!r}",
                clean_code,
            )
            return True, clean_code
        return False, res

    def generate_download_robot(
        self,
        robot_code: str,
        download_type: str,
        main_url: str,
        updated_to: str = "2024-01-01",
        report_name: str = "",
        rules_text: str = "",
        workspace_dir: str = ""
    ) -> Tuple[bool, str]:
        """Genera el código de un robot de descarga según su tipo (Tipo I, II, III o IV)."""
        system_prompt = (
            "Eres el Ingeniero de Datos Senior de DATAX Platform especializado en robots de DESCARGA (Web Scraping y APIs). "
            "Genera el archivo robot.py cumpliendo estrictamente con los estándares oficiales de DATAX:\n"
            "1. IMPORTS Y BASE CLASS OBLIGATORIA (ESTÁNDAR ESTRICTO DE DATAX PLATFORM):\n"
            "   from models.download.Download_Base import Download_Base\n"
            "   from models.download.tools.download_tools import (\n"
            "       format_date, month_to_number, month_abr_to_number, last_day_month, createDirectoryStruct, remove_tmp, text_extract\n"
            "   )\n"
            "   # REGLA ESTRICTA: NO uses bloques try/except en las importaciones. Usa directamente models.download.\n\n"
            f"2. Nombre de clase igual al código del robot: class {robot_code}(Download_Base):\n"
            f"   Al final del archivo alias: Robot = {robot_code}.\n"
            "3. Estructura exacta según el Tipo de descarga solicitado:\n"
            "   - Tipo I: métodos get_file_url(self, main_url, updated_to, key_words='', format='%Y-%m-%d') -> list y compare_files(self, files_paths, updated_to, format='%Y-%m-%d') -> list\n"
            "   - Tipo II: métodos verify_download(self, main_url, updated_to, path, key_words='', format='%Y-%m-%d') -> list y compare_files(self, files_paths, updated_to, format='%Y-%m-%d') -> list\n"
            "   - Tipo III: método check_new_data(self, main_url, updated_to, path, key_words=None, format='%Y-%m-%d') -> list\n"
            "   - Tipo IV: método get_data(self, main_url, path, updated_to, format='%Y-%m-%d') -> str\n"
            "4. Manejar siempre Playwright en modo headless si se requiere navegador con bloques try...finally asegurando browser.close().\n"
            "5. Limpiar siempre la carpeta tmp con shutil.rmtree y os.makedirs(tmp, exist_ok=True).\n"
            "6. Filtrar estrictamente fechas mayores a updated_to (file_date > updated_to).\n"
            "7. Llaves exactas en los diccionarios de retorno: 'tmp_path', 'updated_to', 'download_url'.\n"
            "8. Responder ÚNICAMENTE con el bloque de código Python limpio dentro de ```python ... ```."
        )

        type_map = {
            "Tipo I": "download_type_i",
            "Tipo II": "download_type_ii",
            "Tipo III": "download_type_iii",
            "Tipo IV": "download_type_iv",
        }
        from core.agent_tester import _normalize_download_type
        download_type = _normalize_download_type(download_type)
        example_subfolder = type_map.get(download_type, "download_type_i")
        example_code = load_example(example_subfolder)
        playwright_example = load_example("download_playwright")
        type_section = example_subfolder.replace("download_type_", "tipo_")  # tipo_i, tipo_ii...
        self.last_digest_sections = ["core", type_section]
        rules_digest = load_prompt_digest("download", [type_section], workspace_dir) or (rules_text or "")[:3000]

        user_prompt = f"""
Genera el código completo de robot.py para el siguiente robot de Descarga:
- Código del robot: {robot_code}
- Nombre: {report_name}
- Tipo de Descarga: {download_type}
- URL principal: {main_url}
- Fecha de referencia (updated_to): {updated_to}

EJEMPLO OFICIAL DE REFERENCIA ({download_type}):
```python
{example_code if example_code else '# Usar contrato oficial de ' + download_type}
```

REFERENCIA DE PLAYWRIGHT HEADLESS:
```python
{playwright_example[:1200] if playwright_example else ''}
```

{rules_digest}
"""
        ok, res = self._call_gemini(user_prompt, system_instruction=system_prompt)
        if ok:
            return True, self._clean_code_block(res)
        return False, res

    def heal_robot_code(
        self,
        current_code: str,
        error_message: str,
        robot_code: str,
        task_type: str = "conversion",
        sample_inspection: str = "",
        decimal_separator: str = ",",
        test_logs: Optional[List[str]] = None,
        sample_rows: Optional[List[Dict[str, Any]]] = None,
        previous_errors: Optional[List[str]] = None,
        download_type: str = "",
        extra_instructions: str = "",
    ) -> Tuple[bool, str]:
        """Corrige el código de un robot tras una falla en la ejecución o validación."""
        system_prompt = (
            "Eres el Ingeniero de Datos Senior y Tutor de DATAX Platform. "
            "El código del robot falló en la prueba de validación unitaria. Tu objetivo es CORREGIR el código Python cumpliendo estrictamente los estándares oficiales:\n"
            "1. Las importaciones deben ser ESTRICTAMENTE las oficiales de DATAX Platform, sin try/except ni fallbacks:\n"
            "   Para Conversión:\n"
            "       from models.conversion.Conversion_Base import Conversion_Base\n"
            "       from models.conversion.tools.conversion_tools import to_numeric_datax\n"
            "   Para Descarga:\n"
            "       from models.download.Download_Base import Download_Base\n"
            "       from models.download.tools.download_tools import format_date, month_to_number, last_day_month\n"
            "2. Para Conversión: ÚNICA Y EXCLUSIVAMENTE dos métodos: extraction() y validate_data_results().\n"
            "3. En extraction(), metadata_dict DEBE contener exactamente las 3 llaves: 'file_name', 'titles' (como lista de strings) y 'page_number' (como int).\n"
            "4. NO llamar a insert_metadata() dentro de extraction().\n"
            "5. En validate_data_results(): Retornar False si los datos son válidos, y True solo si hay errores reales.\n"
            "6. Corrige la CAUSA RAÍZ, no escondas el error: está PROHIBIDO forzar validate_data_results() a 'return False' sin validar, "
            "envolver extraction() en try/except que devuelva datos vacíos, o quemar fechas/valores.\n"
            "7. Conserva todo lo que ya funcionaba; cambia solo lo necesario.\n"
            f"8. Mantén el nombre de clase {robot_code} y el alias final Robot = {robot_code}.\n"
            "9. Responde ÚNICAMENTE con el código Python corregido completo dentro de ```python ... ```."
        )

        checklist = load_doc("CHECKLIST_ENTREGA.md")
        contract = TEST_CONVERSION_CONTRACT if task_type == "conversion" else (
            f"El robot es de descarga {download_type}. Debe tener los métodos obligatorios de su tipo."
        )

        history = ""
        if previous_errors:
            history = "INTENTOS ANTERIORES QUE TAMBIÉN FALLARON (no repitas estas soluciones):\n" + "\n".join(
                f"- Intento {i + 1}: {e[:400]}" for i, e in enumerate(previous_errors)
            )

        rows_txt = ""
        if sample_rows:
            rows_txt = "PRIMERAS FILAS QUE PRODUJO EL ROBOT (df_melted):\n" + "\n".join(str(r) for r in sample_rows[:10])

        passed_steps = "\n".join(test_logs or []) or "(ninguno)"

        user_prompt = f"""
El robot {robot_code} ({task_type}) produjo el siguiente error durante la ejecución del test oficial:

ERROR / TRACEBACK:
{error_message[:6000]}

PASOS DEL TEST QUE YA PASARON:
{passed_steps}

{rows_txt}

{history}

{contract}

ESTRUCTURA REAL DEL ARCHIVO DE MUESTRA (coordenadas 1-based):
{sample_inspection[:12000] if sample_inspection else '(no disponible)'}

INSTRUCCIONES ORIGINALES / TAIGA:
{extra_instructions[:3000] if extra_instructions else '(ninguna)'}

CÓDIGO ACTUAL:
```python
{current_code}
```

CHECKLIST OFICIAL DE CALIDAD:
{checklist[:3500] if checklist else ''}

Analiza la causa raíz del error (ej. índice fuera de rango, tipos de datos, jerarquía rota, método no encontrado, etc.) usando la estructura real del archivo,
y genera la versión corregida completa del archivo robot.py.
"""
        ok, res = self._call_gemini(user_prompt, system_instruction=system_prompt)
        if ok:
            clean_code = self._clean_code_block(res)
            clean_code = re.sub(
                r"decimal_separator\s*=\s*decimal_separator\b",
                f"decimal_separator={decimal_separator!r}",
                clean_code,
            )
            return True, clean_code
        return False, res

    def generate_and_heal(
        self,
        report_code: str,
        robot_type: str = "conversion",
        sample_path: str = "",
        extra_instructions: str = "",
        report_name: str = "",
        max_attempts: int = 4,
        key_words: Optional[str] = None,
        page_number: Optional[int] = None,
        decimal_separator: Optional[str] = None,
        download_type: Optional[str] = None,
        initial_code: str = "",
        on_event=None,
        workspace_dir: str = "",
        report_params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Bucle generar -> probar -> corregir hasta que el robot pase el test oficial.

        on_event(msg, level) se llama en cada paso para emitir logs en vivo.
        """
        from core.agent_tester import test_conversion_robot_code, validate_download_robot_structure

        def emit(msg: str, level: str = "info"):
            if on_event:
                try:
                    on_event(msg, level)
                except Exception:
                    pass

        if on_event and not self.on_log:
            self.on_log = on_event

        params = parse_instruction_params(extra_instructions)
        kw = key_words if key_words is not None else params["key_words"]
        pg = page_number if page_number is not None else params["page_number"]
        dec = decimal_separator or params["decimal_separator"]
        template = ""
        if report_params:
            kw = report_params.get("key_words")
            pg = report_params.get("page_number")
            dec = report_params.get("decimal_separator") or dec
            template = report_params.get("template_path") or ""
        dtype = download_type or params["download_type"]
        is_download = (robot_type or "").lower() == "download"

        inspection = ""
        if not is_download and sample_path and os.path.isfile(sample_path):
            try:
                inspection = inspect_sample_file(sample_path, page_number=pg or 1, target_sheet=params["target_sheet"], decimal_separator=dec or "")
            except Exception as exc:
                inspection = f"No se pudo inspeccionar la muestra: {exc}"

        attempts: List[Dict[str, Any]] = []
        total_tokens = 0
        summary: List[str] = []
        res: Dict[str, Any] = {}

        if initial_code.strip():
            code = initial_code
            summary.append("♻️ Partiendo del código existente en el editor")
        else:
            emit(f"[Intento 1] Generando robot {report_code} con IA...")
            code, gen_summary = self.generate_robot_code(
                report_code=report_code,
                robot_type=robot_type,
                sample_path=sample_path,
                extra_instructions=extra_instructions,
                workspace_dir=workspace_dir,
                report_name=report_name,
                report_params=report_params,
            )
            summary.extend(gen_summary)
            total_tokens += (self.last_token_usage or {}).get("total_tokens", 0)

        from core.robot_autofix import try_autofix

        previous_errors: List[str] = []
        ai_fixes = 0          # rondas de corrección con IA (consumen tokens)
        auto_fixes = 0        # correcciones automáticas sin IA
        auto_fixed_stages = set()
        max_auto_fixes = 4
        attempt = 0
        while True:
            attempt += 1
            emit(f"[Prueba {attempt}] Ejecutando test oficial...")
            if is_download:
                res = validate_download_robot_structure(code, report_code, dtype)
            else:
                res = test_conversion_robot_code(
                    code, report_code, sample_path,
                    key_words=kw, page_number=pg, decimal_separator=dec, template_path=template,
                )
            for line in res.get("logs", []):
                emit(f"   {line}", "error" if line.startswith("[FAIL]") else "info")

            attempts.append({
                "attempt": attempt,
                "success": bool(res.get("success")),
                "stage": res.get("stage"),
                "error": (res.get("error") or "")[:2000],
                "fixed_by": None,
            })

            if res.get("success"):
                emit(f"[Prueba {attempt}] ✅ El robot pasa el test oficial.")
                summary.append(
                    f"✅ Test oficial superado en la prueba {attempt} "
                    f"({ai_fixes} corrección(es) con IA, {auto_fixes} automática(s) sin IA)"
                )
                return {
                    "success": True, "robot_code": code, "attempts": attempts,
                    "test_result": res, "summary": summary, "total_tokens": total_tokens,
                    "ai_fixes": ai_fixes, "auto_fixes": auto_fixes,
                }

            stage = res.get("stage")
            if stage == "precheck":
                emit(f"[Abortado] {res.get('error')}", "error")
                break

            # 1) Corrección automática sin IA (0 tokens), una vez por tipo de falla
            if not is_download and stage not in auto_fixed_stages and auto_fixes < max_auto_fixes:
                fixed_code, description = try_autofix(code, report_code, res)
                if fixed_code:
                    auto_fixes += 1
                    auto_fixed_stages.add(stage)
                    attempts[-1]["fixed_by"] = "auto"
                    emit(f"[Prueba {attempt}] 🔧 Corrección automática sin IA: {description}")
                    code = fixed_code
                    continue
                emit(f"   (sin corrección automática: {description})")

            # 2) Corrección con IA
            if ai_fixes >= max_attempts - 1:
                break
            ai_fixes += 1
            attempts[-1]["fixed_by"] = "ia"
            emit(f"[Prueba {attempt}] ❌ Falló en '{stage}'. Pidiendo corrección a la IA ({ai_fixes}/{max_attempts - 1})...", "warning")
            ok, healed = self.heal_robot_code(
                current_code=code,
                error_message=res.get("error") or "",
                robot_code=report_code,
                task_type="download" if is_download else "conversion",
                sample_inspection=inspection,
                decimal_separator=dec,
                test_logs=res.get("logs"),
                sample_rows=res.get("sample_rows"),
                previous_errors=previous_errors,
                download_type=dtype,
                extra_instructions=extra_instructions,
            )
            previous_errors.append(f"[{stage}] {(res.get('error') or '')[:400]}")
            if self.last_token_usage:
                total_tokens += self.last_token_usage.get("total_tokens", 0)
                record_token_usage(
                    module="autogenerate", action="heal_robot",
                    usage=self.last_token_usage, report_code=report_code,
                )
            if not ok:
                emit(f"[IA ERROR] No se pudo corregir: {healed}", "error")
                break
            code = healed
            # El código nuevo puede volver a necesitar las correcciones automáticas
            auto_fixed_stages.clear()

        summary.append(
            f"⚠️ El robot no pasó el test tras {len(attempts)} prueba(s) "
            f"({ai_fixes} corrección(es) con IA, {auto_fixes} automática(s)); revisa el último error."
        )
        return {
            "success": False, "robot_code": code, "attempts": attempts,
            "test_result": res, "summary": summary, "total_tokens": total_tokens,
            "ai_fixes": ai_fixes, "auto_fixes": auto_fixes,
        }

    def generate_robot_code(
        self,
        report_code: str,
        robot_type: str = "conversion",
        sample_path: str = "",
        extra_instructions: str = "",
        workspace_dir: str = "",
        report_name: str = "",
        report_params: Optional[Dict[str, Any]] = None,
    ) -> Tuple[str, List[str]]:
        """
        Orquesta la generación completa del robot con IA.
        Retorna (robot_code, summary_list).
        """
        rules_text = load_datax_rules(workspace_dir)
        summary = []

        params = parse_instruction_params(extra_instructions)
        main_url = params["main_url"]
        download_type = params["download_type"]
        updated_to = params["updated_to"]
        page_number = params["page_number"]
        decimal_separator = params["decimal_separator"]
        key_words = params["key_words"]
        target_sheet = params["target_sheet"]
        parsed_rep_name = params["report_name"] or report_name

        if report_params:
            # La tabla report manda: son los valores con los que corre el test oficial
            page_number = report_params.get("page_number")
            key_words = report_params.get("key_words")
            decimal_separator = report_params.get("decimal_separator") or decimal_separator
            extra_instructions = (
                "PARÁMETROS REALES DEL TEST OFICIAL (tabla report de platform_db):\n"
                f"- page_number = {page_number!r}\n"
                f"- key_words = {key_words!r}\n"
                f"- decimal_separator = {decimal_separator!r}\n"
                f"- template_path = {report_params.get('template_path')!r}\n\n"
                + (extra_instructions or "")
            )
            summary.append(f"🗄️ Parámetros de platform_db: page_number={page_number!r}, key_words={key_words!r}")

        # Determinar si es descarga
        is_download = (robot_type.lower() == "download") or (
            report_code.startswith("D_") and not re.search(r"_\d{2}$", report_code)
        )
        self.last_token_usage = None

        if not is_download:
            inspection_text = ""
            if sample_path and os.path.isfile(sample_path):
                summary.append(f"📁 Inspeccionando muestra: {os.path.basename(sample_path)}")
                try:
                    inspection_text = inspect_sample_file(sample_path, page_number=page_number or 1, target_sheet=target_sheet, decimal_separator=decimal_separator or "")
                except Exception as e:
                    inspection_text = f"No se pudo extraer detalle de la muestra: {e}"

            summary.append("📜 Aplicando Regla Estricta de 2 Métodos (extraction, validate_data_results)")
            ok, res_code = self.generate_conversion_robot(
                robot_code=report_code,
                report_name=parsed_rep_name or report_code,
                page_number=page_number if page_number is not None else 1,
                decimal_separator=decimal_separator,
                key_words=key_words or "",
                sample_inspection=inspection_text,
                target_sheet=target_sheet,
                rules_text=rules_text,
                extra_instructions=extra_instructions,
                workspace_dir=workspace_dir
            )
            if not ok:
                raise RuntimeError(f"Falla en generación con IA: {res_code}")

            if self.last_token_usage:
                record_token_usage(
                    module="autogenerate",
                    action="generate_conversion",
                    usage=self.last_token_usage,
                    report_code=report_code,
                )
                tu = self.last_token_usage
                summary.append(
                    f"🪙 Tokens Gemini ({tu['model']}): {tu['total_tokens']:,} total "
                    f"(Prompt: {tu['prompt_tokens']:,} | Respuesta: {tu['completion_tokens']:,})"
                )

            summary.append("✅ Estructura base de extracción y validación generada exitosamente.")
            return res_code, summary
        else:
            summary.append(f"🌐 Generando robot de Descarga ({download_type}) para {report_code}")
            ok, res_code = self.generate_download_robot(
                robot_code=report_code,
                download_type=download_type,
                main_url=main_url,
                updated_to=updated_to,
                report_name=report_code,
                rules_text=rules_text
            )
            if not ok:
                raise RuntimeError(f"Falla en generación con IA: {res_code}")

            if self.last_token_usage:
                record_token_usage(
                    module="autogenerate",
                    action="generate_download",
                    usage=self.last_token_usage,
                    report_code=report_code,
                )
                tu = self.last_token_usage
                summary.append(
                    f"🪙 Tokens Gemini ({tu['model']}): {tu['total_tokens']:,} total "
                    f"(Prompt: {tu['prompt_tokens']:,} | Respuesta: {tu['completion_tokens']:,})"
                )

            summary.append("✅ Estructura oficial de descarga generada exitosamente.")
            return res_code, summary
