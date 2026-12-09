import os
import asyncio
import shutil
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional, List, Dict, Any
from server.dependencies import get_current_config
from server.utils.logger_stream import log_manager
from core.taiga_client import TaigaClient
from core.agent_generator import (
    AgentGenerator,
    inspect_sample_file,
    load_datax_rules,
    load_doc,
    load_example,
)
from core.agent_tester import test_conversion_robot_code, validate_download_robot_structure
from core.agent_generator import parse_instruction_params
from core.report_params import fetch_report_params

router = APIRouter(prefix="/api/autogenerate", tags=["AutoGenerate AI"])

class FetchAttachmentRequest(BaseModel):
    task_id: int
    attachment_id: int
    filename: str

class DownloadAttachmentRequest(BaseModel):
    attachment_url: str
    filename: str

class GenerateRobotRequest(BaseModel):
    report_code: str
    robot_type: str  # conversion / download
    sample_path: str
    instructions: Optional[str] = ""
    report_name: Optional[str] = ""

class ExportToV2Request(BaseModel):
    report_code: str
    robot_type: str  # conversion / download
    robot_code: str
    parent_code: Optional[str] = None
    sample_path: Optional[str] = None

class TestRobotRequest(BaseModel):
    report_code: str
    robot_code: str
    sample_path: Optional[str] = ""
    robot_type: str = "conversion"
    instructions: Optional[str] = ""
    key_words: Optional[str] = None
    page_number: Optional[int] = None
    decimal_separator: Optional[str] = None
    download_type: Optional[str] = None

class GenerateAndHealRequest(BaseModel):
    report_code: str
    robot_type: str = "conversion"
    sample_path: Optional[str] = ""
    instructions: Optional[str] = ""
    report_name: Optional[str] = ""
    max_attempts: int = 4
    key_words: Optional[str] = None
    page_number: Optional[int] = None
    decimal_separator: Optional[str] = None
    download_type: Optional[str] = None
    initial_code: Optional[str] = ""


async def _load_report_params(report_code: str, robot_type: str):
    """Lee de platform_db los parámetros con los que corre el test oficial (solo conversión)."""
    if robot_type != "conversion":
        return None
    params, msg = await asyncio.to_thread(fetch_report_params, report_code, get_current_config())
    if params:
        await log_manager.broadcast(f"[Plataforma] Parámetros del test oficial: {msg}", "info", "autogenerate")
    else:
        await log_manager.broadcast(
            f"[Plataforma] ⚠️ Sin parámetros de platform_db ({msg}); se usan los de Taiga.", "warning", "autogenerate"
        )
    return params


def _resolve_sample_path(sample_path: str, report_code: str) -> str:
    """Busca el Excel/PDF de muestra; descarta imágenes (.png/.jpg) del Convert Image."""
    cfg = get_current_config()
    new_repo = cfg.get("new_repo") or "."
    sample = sample_path or ""
    if sample and not os.path.isfile(sample):
        candidates = [
            os.path.join(new_repo, "attachtments", os.path.basename(sample)),
            os.path.join(".", "attachtments", os.path.basename(sample)),
        ]
        if "_" in report_code:
            candidates.append(os.path.join(new_repo, "models", "conversion", report_code.split("_")[0], os.path.basename(sample)))
        for c in candidates:
            if os.path.isfile(c):
                sample = c
                break

    data_exts = (".xlsx", ".xls", ".xlsm", ".pdf", ".csv")
    if sample and os.path.isfile(sample) and os.path.splitext(sample)[1].lower() in data_exts:
        return sample

    clean_num = "".join(filter(str.isdigit, report_code))
    search_dirs = [os.path.join(new_repo, "attachtments"), os.path.join(".", "attachtments")]
    if len(clean_num) >= 9:
        search_dirs.append(os.path.join(new_repo, "models", "conversion", f"C_BO_{clean_num[:9]}"))
    for s_dir in search_dirs:
        if not os.path.isdir(s_dir):
            continue
        for fname in os.listdir(s_dir):
            if os.path.splitext(fname)[1].lower() in data_exts and (
                (clean_num and clean_num in "".join(filter(str.isdigit, fname))) or report_code in fname
            ):
                return os.path.join(s_dir, fname)
    return sample

@router.get("/taiga-tasks")
def get_taiga_tasks():
    cfg = get_current_config()
    try:
        client = TaigaClient(
            cfg.get("taiga_host") or "https://investigaciontaiga.datax.com.bo",
            cfg.get("taiga_user") or "",
            cfg.get("taiga_pass") or "",
            cfg.get("taiga_project_slug") or "procesamiento-de-archivos-2"
        )
        ok, msg = client.authenticate()
        if not ok:
            raise HTTPException(status_code=401, detail=f"Error autenticando en Taiga: {msg}")

        stories = client.get_user_stories()
        formatted_tasks = []
        for s in stories:
            meta = client.parse_story_metadata(s)
            formatted_tasks.append({
                "id": s.get("id"),
                "ref": s.get("ref"),
                "subject": s.get("subject"),
                "status": meta.get("status") or (s.get("status_extra_info") or {}).get("name", "Unknown"),
                "status_color": (s.get("status_extra_info") or {}).get("color", "#024ad8"),
                "assigned_to": meta.get("assigned_to"),
                "task_type": meta.get("task_type", "conversion"),
                "robot_code": meta.get("robot_code"),
                "report_name": meta.get("report_name"),
                "main_url": meta.get("main_url"),
                "download_type": meta.get("download_type", "Tipo I"),
                "page_number": meta.get("page_number", 1),
                "decimal_separator": meta.get("decimal_separator", ","),
                "key_words": meta.get("key_words", ""),
                "periodicity": meta.get("periodicity", "Diario"),
                "updated_to": meta.get("updated_to", "2024-01-01"),
                "raw_description": meta.get("raw_description", "")
            })

        return {"tasks": formatted_tasks, "total": len(formatted_tasks)}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error consultando Taiga: {str(e)}")

@router.get("/story/{story_ref}")
def get_story_detail(story_ref: int):
    cfg = get_current_config()
    try:
        client = TaigaClient(
            cfg.get("taiga_host") or "https://investigaciontaiga.datax.com.bo",
            cfg.get("taiga_user") or "",
            cfg.get("taiga_pass") or "",
            cfg.get("taiga_project_slug") or "procesamiento-de-archivos-2"
        )
        client.authenticate()
        ok, msg, detail = client.get_story_detail(story_ref)
        if not ok:
            raise HTTPException(status_code=404, detail=msg)
        return {
            "detail": detail,
            "attachments": detail.get("all_attachments", []),
            "custom_attributes": detail.get("custom_attributes", {}),
            "convert_image": detail.get("convert_image", "")
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error obteniendo detalle de historia: {str(e)}")

@router.post("/download-attachment")
def download_attachment(req: DownloadAttachmentRequest):
    cfg = get_current_config()
    try:
        client = TaigaClient(
            cfg.get("taiga_host") or "https://investigaciontaiga.datax.com.bo",
            cfg.get("taiga_user") or "",
            cfg.get("taiga_pass") or "",
            cfg.get("taiga_project_slug") or "procesamiento-de-archivos-2"
        )
        client.authenticate()
        
        target_dir = os.path.join(cfg.get("new_repo") or ".", "attachtments")
        os.makedirs(target_dir, exist_ok=True)
        dest_path = os.path.join(target_dir, req.filename)
        
        ok, msg = client.download_attachment(req.attachment_url, dest_path)
        if not ok:
            raise HTTPException(status_code=500, detail=msg)
        return {"success": True, "path": dest_path, "filename": req.filename, "message": msg}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error descargando adjunto: {str(e)}")

@router.post("/inspect-sample")
def inspect_sample(sample_path: str):
    if not os.path.isfile(sample_path):
        raise HTTPException(status_code=404, detail="Archivo de muestra no encontrado")
    info = inspect_sample_file(sample_path)
    return {"info": info}

@router.post("/generate-robot")
async def generate_robot(req: GenerateRobotRequest):
    try:
        cfg = get_current_config()
        api_key = cfg.get("gemini_api_key") or ""
        if not api_key:
            raise HTTPException(status_code=400, detail="GEMINI_API_KEY no configurada. Por favor define GEMINI_API_KEY en tu archivo .env.")

        sample = _resolve_sample_path(req.sample_path, req.report_code)

        if sample and os.path.isfile(sample):
            await log_manager.broadcast(f"[Muestra] Inspeccionando archivo: {os.path.basename(sample)}", "info", "autogenerate")
        else:
            await log_manager.broadcast("[Muestra] ⚠️ No se encontró archivo Excel/PDF de muestra para este reporte.", "warning", "autogenerate")

        await log_manager.broadcast(f"Generando robot {req.report_code} con IA...", "info", "autogenerate")
        generator = AgentGenerator(api_key=api_key)
        loop = asyncio.get_running_loop()
        generator.on_log = lambda msg, level="info": asyncio.run_coroutine_threadsafe(
            log_manager.broadcast(msg, level, "autogenerate"), loop
        )

        report_params = await _load_report_params(req.report_code, req.robot_type)
        code, summary = await asyncio.to_thread(
            generator.generate_robot_code,
            report_params=report_params,
            report_code=req.report_code,
            robot_type=req.robot_type,
            sample_path=sample,
            extra_instructions=req.instructions,
            report_name=req.report_name or ""
        )
        
        await log_manager.broadcast("¡Código generado con éxito!", "info", "autogenerate")
        if generator.last_token_usage:
            tu = generator.last_token_usage
            await log_manager.broadcast(
                f"[Gemini Tokens] {tu.get('model')}: {tu.get('total_tokens', 0):,} total "
                f"(Prompt: {tu.get('prompt_tokens', 0):,} | Respuesta: {tu.get('completion_tokens', 0):,})",
                "info",
                "autogenerate",
            )
        return {
            "report_code": req.report_code,
            "robot_code": code,
            "summary": summary,
            "token_usage": generator.last_token_usage,
            "sample_path": sample,
        }
    except HTTPException:
        raise
    except Exception as exc:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Falla al generar robot: {str(exc)}")

@router.post("/test-robot")
async def test_robot(req: TestRobotRequest):
    await log_manager.broadcast(f"Validando robot {req.report_code}...", "info", "autogenerate")
    params = parse_instruction_params(req.instructions or "")
    if req.robot_type == "conversion":
        sample = _resolve_sample_path(req.sample_path or "", req.report_code)
        db = await _load_report_params(req.report_code, req.robot_type)
        if db:
            kw, pg, dec, template = db["key_words"], db["page_number"], db["decimal_separator"], db["template_path"]
        else:
            kw = req.key_words if req.key_words is not None else params["key_words"]
            pg = req.page_number if req.page_number is not None else params["page_number"]
            dec = req.decimal_separator or params["decimal_separator"]
            template = ""
        res = await asyncio.to_thread(
            test_conversion_robot_code,
            req.robot_code,
            req.report_code,
            sample,
            key_words=kw,
            page_number=pg,
            decimal_separator=dec,
            template_path=template,
        )
    else:
        res = await asyncio.to_thread(
            validate_download_robot_structure,
            req.robot_code,
            req.report_code,
            req.download_type or params["download_type"],
        )

    for line in res.get("logs", []):
        lvl = "error" if line.startswith("[FAIL]") else ("warning" if line.startswith("[WARN") else "info")
        await log_manager.broadcast(line, lvl, "autogenerate")
    if not res.get("success"):
        await log_manager.broadcast(f"[Validador] Falló en etapa '{res.get('stage')}': {(res.get('error') or '')[:500]}", "error", "autogenerate")

    return res

@router.post("/generate-and-heal")
async def generate_and_heal(req: GenerateAndHealRequest):
    """Genera el robot y lo corrige automáticamente hasta que pase el test oficial."""
    cfg = get_current_config()
    api_key = cfg.get("gemini_api_key") or ""
    if not api_key:
        raise HTTPException(status_code=400, detail="GEMINI_API_KEY no configurada. Por favor define GEMINI_API_KEY en tu archivo .env.")

    sample = _resolve_sample_path(req.sample_path or "", req.report_code)
    if req.robot_type == "conversion":
        if sample and os.path.isfile(sample):
            await log_manager.broadcast(f"[Muestra] Usando archivo: {os.path.basename(sample)}", "info", "autogenerate")
        else:
            raise HTTPException(
                status_code=400,
                detail="No se encontró el Excel/PDF de muestra. Descarga el adjunto de Taiga antes de generar con auto-corrección.",
            )

    loop = asyncio.get_running_loop()

    def on_event(msg: str, level: str = "info"):
        asyncio.run_coroutine_threadsafe(log_manager.broadcast(msg, level, "autogenerate"), loop)

    generator = AgentGenerator(api_key=api_key)
    report_params = await _load_report_params(req.report_code, req.robot_type)
    try:
        result = await asyncio.to_thread(
            generator.generate_and_heal,
            report_params=report_params,
            report_code=req.report_code,
            robot_type=req.robot_type,
            sample_path=sample,
            extra_instructions=req.instructions or "",
            report_name=req.report_name or "",
            max_attempts=max(1, min(req.max_attempts, 6)),
            key_words=req.key_words,
            page_number=req.page_number,
            decimal_separator=req.decimal_separator,
            download_type=req.download_type,
            initial_code=req.initial_code or "",
            on_event=on_event,
        )
    except Exception as exc:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Falla en generación con auto-corrección: {exc}")

    result["sample_path"] = sample
    result["report_code"] = req.report_code
    return result

@router.post("/export-to-v2")
async def export_to_v2(req: ExportToV2Request):
    cfg = get_current_config()
    new_repo = cfg.get("new_repo") or ""
    if not new_repo or not os.path.isdir(new_repo):
        raise HTTPException(
            status_code=400,
            detail=f"Directorio de repositorio V2 no configurado o no existe: '{new_repo}'. Configúralo en Configuración / .env (NEW_REPO_PATH)."
        )

    saved_files = []

    if req.robot_type == "conversion":
        parent_code = req.parent_code
        if not parent_code:
            parts = req.report_code.split("_")
            if len(parts) >= 4 and parts[0] == "D":
                parent_code = f"C_{parts[1]}_{parts[2]}"
            elif req.report_code.startswith("D_"):
                parent_code = req.report_code.replace("D_", "C_")
            else:
                parent_code = req.report_code

        target_dir = os.path.join(new_repo, "models", "conversion", parent_code)
        os.makedirs(target_dir, exist_ok=True)
        target_py = os.path.join(target_dir, f"{req.report_code}.py")

        with open(target_py, "w", encoding="utf-8") as f:
            f.write(req.robot_code)
        saved_files.append(target_py)

        # Copiar muestra si existe
        sample_path = req.sample_path
        if sample_path:
            if not os.path.isfile(sample_path):
                candidates = [
                    os.path.join(".", sample_path),
                    os.path.join(".", "attachtments", os.path.basename(sample_path)),
                    os.path.join(new_repo, "attachtments", os.path.basename(sample_path)),
                ]
                for c in candidates:
                    if os.path.isfile(c):
                        sample_path = c
                        break

            if sample_path and os.path.isfile(sample_path):
                sample_dest = os.path.join(target_dir, os.path.basename(sample_path))
                try:
                    shutil.copy2(sample_path, sample_dest)
                    saved_files.append(sample_dest)
                except Exception as e:
                    print(f"Warning: No se pudo copiar muestra: {e}")

        msg = f"Robot de conversión exportado a V2: models/conversion/{parent_code}/{req.report_code}.py"
        await log_manager.broadcast(f"[EXPORT V2] {msg}", "info", "autogenerate")
        return {
            "success": True,
            "message": msg,
            "path": target_py,
            "parent_code": parent_code,
            "target_dir": target_dir,
            "saved_files": saved_files,
            "robot_type": "conversion"
        }
    else:
        # Descarga
        target_dir = os.path.join(new_repo, "models", "download", req.report_code)
        os.makedirs(target_dir, exist_ok=True)
        target_py = os.path.join(target_dir, f"{req.report_code}.py")

        with open(target_py, "w", encoding="utf-8") as f:
            f.write(req.robot_code)
        saved_files.append(target_py)

        msg = f"Robot de descarga exportado a V2: models/download/{req.report_code}/{req.report_code}.py"
        await log_manager.broadcast(f"[EXPORT V2] {msg}", "info", "autogenerate")
        return {
            "success": True,
            "message": msg,
            "path": target_py,
            "target_dir": target_dir,
            "saved_files": saved_files,
            "robot_type": "download"
        }

@router.get("/docs")
def get_docs():
    rules = load_datax_rules()
    return {
        "rules": rules
    }
