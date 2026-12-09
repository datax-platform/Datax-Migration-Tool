import os
import shutil
import asyncio
from typing import Optional, List, Dict, Any
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import text

from server.dependencies import get_current_config, get_engine, get_data_engine
from server.utils.logger_stream import log_manager
from core.taiga_client import TaigaClient
from core.deployer import trigger_dag_on_server
from core.agent_monitor import (
    extract_incident_identifiers,
    find_local_robot_file,
    find_local_sqlite_files,
    collect_db_context,
    collect_remote_evidence,
    update_sqlite_columns_to_review,
    verify_four_surfaces,
    fetch_pipeline_audit,
    analyze_incident_with_gemini,
    validate_two_methods_rule,
)

router = APIRouter(prefix="/api/monitor", tags=["Maintenance Monitor AI"])

DEFAULT_MONITOR_PROJECT_SLUG = "airflow-dags-maintenance-hub"


def _build_taiga_client(project_slug: Optional[str] = None) -> TaigaClient:
    cfg = get_current_config()
    slug = (project_slug or "").strip() or DEFAULT_MONITOR_PROJECT_SLUG
    return TaigaClient(
        host=cfg.get("taiga_host", "https://investigaciontaiga.datax.com.bo"),
        username=cfg.get("taiga_user", ""),
        password=cfg.get("taiga_pass", ""),
        project_slug=slug,
    )


class AnalyzeTicketRequest(BaseModel):
    ref: int
    project_slug: Optional[str] = DEFAULT_MONITOR_PROJECT_SLUG
    extra_logs: Optional[str] = ""


class ExecuteActionRequest(BaseModel):
    action: str  # "run_sql" | "save_code" | "update_taiga" | "fix_sqlite_and_clean" | "trigger_dag"
    ref: Optional[int] = None
    project_slug: Optional[str] = DEFAULT_MONITOR_PROJECT_SLUG
    sql_commands: Optional[List[str]] = None
    robot_code: Optional[str] = ""
    robot_type: Optional[str] = "unknown"
    target_file_path: Optional[str] = ""
    code_patch: Optional[str] = ""
    taiga_status_id: Optional[int] = None
    taiga_comment: Optional[str] = ""
    sqlite_targets: Optional[List[str]] = None
    sqlite_columns_to_review: Optional[List[str]] = None
    sqlite_drop_columns: Optional[List[str]] = None
    anomaly_cleanup_paths: Optional[List[str]] = None
    dag_id: Optional[str] = ""
    dag_conf: Optional[Dict[str, Any]] = None


@router.get("/tickets")
async def list_monitor_tickets(
    project_slug: str = DEFAULT_MONITOR_PROJECT_SLUG,
    status: str = "New",
):
    """Lista las tarjetas del tablero Kanban de mantenimiento en Taiga."""
    client = _build_taiga_client(project_slug)
    ok, msg, proj = await asyncio.to_thread(client.get_project_info)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)

    statuses, stories = await asyncio.gather(
        asyncio.to_thread(client.get_statuses),
        asyncio.to_thread(client.get_user_stories, status_name=None if status == "Todos" else status),
    )

    items = []
    for s in stories:
        subject = s.get("subject", "")
        desc = s.get("description", "") or ""
        ident = extract_incident_identifiers(subject, desc)
        st_info = s.get("status_extra_info") or {}
        assigned_info = s.get("assigned_to_extra_info") or {}
        items.append({
            "id": s.get("id"),
            "ref": s.get("ref"),
            "version": s.get("version", 1),
            "subject": subject,
            "status": st_info.get("name", "Unknown"),
            "status_id": s.get("status"),
            "status_color": st_info.get("color", "#636363"),
            "assigned_to": assigned_info.get("full_name_display") or assigned_info.get("username") or "Sin asignar",
            "created_date": s.get("created_date"),
            "modified_date": s.get("modified_date"),
            "tags": [t[0] for t in (s.get("tags") or []) if isinstance(t, list) and t],
            "robot_code": ident["robot_code"],
            "country": ident["country"],
            "process_type": ident["process_type"],
            "dag_id": ident["dag_id"],
            "description_preview": desc[:260],
        })

    return {
        "success": True,
        "project": {
            "id": proj.get("id"),
            "name": proj.get("name"),
            "slug": project_slug,
        },
        "statuses": [{"id": st.get("id"), "name": st.get("name"), "color": st.get("color")} for st in statuses],
        "tickets": items,
        "total": len(items),
    }


@router.get("/tickets/{ref}")
async def get_monitor_ticket_detail(
    ref: int,
    project_slug: str = DEFAULT_MONITOR_PROJECT_SLUG,
):
    """Obtiene detalle completo del ticket + platform_db + inspección remota vía SSH + código local."""
    client = _build_taiga_client(project_slug)
    ok, msg, detail = await asyncio.to_thread(client.get_story_detail, ref)
    if not ok:
        raise HTTPException(status_code=404, detail=msg)

    story_id = detail.get("id")
    comments = await asyncio.to_thread(client.get_story_comments, story_id) if story_id else []
    ident = extract_incident_identifiers(detail.get("subject", ""), detail.get("description", ""), comments)

    cfg = get_current_config()
    db_ctx = await asyncio.to_thread(collect_db_context, get_engine(), ident["robot_code"])
    robot_code = db_ctx.get("resolved_code") or ident["robot_code"]
    ident["robot_code"] = robot_code

    local_path = find_local_robot_file(cfg.get("new_repo", ""), robot_code, ident["process_type"])
    local_sqlites = find_local_sqlite_files(cfg.get("new_repo", ""), robot_code)
    robot_code_content = ""
    if local_path and os.path.isfile(local_path):
        try:
            with open(local_path, "r", encoding="utf-8", errors="ignore") as f:
                robot_code_content = f.read()
        except Exception:
            robot_code_content = ""

    remote_ev = await asyncio.to_thread(collect_remote_evidence, cfg, ident, db_ctx)
    st_info = detail.get("status_extra_info") or {}

    return {
        "success": True,
        "ticket": {
            "id": story_id,
            "ref": detail.get("ref"),
            "version": detail.get("version", 1),
            "subject": detail.get("subject", ""),
            "description": detail.get("description", "") or "",
            "status": st_info.get("name", "Unknown"),
            "status_id": detail.get("status"),
            "comments": comments,
            "attachments": [
                {"id": a.get("id"), "name": a.get("name"), "url": a.get("url")}
                for a in (detail.get("all_attachments") or [])
            ],
            **ident,
        },
        "db_context": db_ctx,
        "remote_evidence": remote_ev,
        "local_robot": {
            "found": bool(local_path),
            "path": local_path or "",
            "code": robot_code_content,
            "local_sqlites": local_sqlites,
        },
    }


@router.get("/audit")
async def get_pipeline_audit(country: str = "BO"):
    """Consulta el endpoint de Pipeline Monitor (10.0.0.16:8090) si está accesible."""
    res = await asyncio.to_thread(fetch_pipeline_audit, country)
    return res


@router.get("/verify")
async def verify_incident_surfaces(robot_code: str, country: str = "BO"):
    """Verifica las 4 superficies de cierre (platform_db, conversion_exceptions, DATA_DB y Pipeline Monitor)."""
    cfg = get_current_config()
    engine = get_engine()
    db_ctx = await asyncio.to_thread(collect_db_context, engine, robot_code)
    resolved_code = db_ctx.get("resolved_code") or robot_code
    res = await asyncio.to_thread(
        verify_four_surfaces,
        cfg,
        engine,
        get_data_engine(country),
        resolved_code,
        country,
    )
    return {"success": True, "resolved_code": resolved_code, **res}


@router.post("/analyze")
async def analyze_ticket(payload: AnalyzeTicketRequest):
    """Pasa el ticket + platform_db + SQLites remotos + código al agente Gemini para diagnóstico."""
    await log_manager.broadcast(
        f"[Monitor IA] Recolectando evidencia (Taiga + DB + SSH SQLites) del ticket #{payload.ref}...",
        "info",
        "monitor",
    )
    detail_data = await get_monitor_ticket_detail(payload.ref, payload.project_slug or DEFAULT_MONITOR_PROJECT_SLUG)
    ticket = detail_data["ticket"]
    db_ctx = detail_data["db_context"]
    remote_ev = detail_data["remote_evidence"]
    local_robot = detail_data["local_robot"]

    if remote_ev.get("available"):
        await log_manager.broadcast(
            f"[Monitor IA] Evidencia SSH recolectada en {remote_ev.get('remote_dir')} "
            f"(anomalías: {len(remote_ev.get('anomaly_dirs') or [])}).",
            "info",
            "monitor",
        )
    else:
        await log_manager.broadcast(
            f"[Monitor IA] SSH no disponible ({remote_ev.get('error', 'sin conexión')}); analizando con Taiga/DB/local.",
            "warning",
            "monitor",
        )

    cfg = get_current_config()
    await log_manager.broadcast(
        f"[Monitor IA] Analizando incidente '{ticket.get('subject', '')}' con Gemini...", "info", "monitor"
    )

    result = await asyncio.to_thread(
        analyze_incident_with_gemini,
        ticket=ticket,
        db_context=db_ctx,
        remote_evidence=remote_ev,
        robot_code_content=local_robot.get("code", ""),
        robot_file_path=local_robot.get("path", ""),
        extra_logs=payload.extra_logs or "",
        api_key=cfg.get("gemini_api_key", ""),
    )

    if not result.get("success"):
        await log_manager.broadcast(
            f"[Monitor IA] Error en análisis: {result.get('error')}", "error", "monitor"
        )
        raise HTTPException(status_code=500, detail=result.get("error", "Error analizando incidente"))

    analysis = result["analysis"]
    await log_manager.broadcast(
        f"[Monitor IA] Diagnóstico listo ({result.get('model_used')}): "
        f"[{analysis.get('category')}] {analysis.get('category_label')}",
        "success",
        "monitor",
    )
    return result


@router.post("/execute")
async def execute_validated_action(payload: ExecuteActionRequest):
    """Ejecuta únicamente la acción validada y aprobada explícitamente por el revisor humano."""
    action = payload.action
    cfg = get_current_config()

    if action == "run_sql":
        commands = [c.strip() for c in (payload.sql_commands or []) if c and c.strip()]
        if not commands:
            raise HTTPException(status_code=400, detail="No hay sentencias SQL para ejecutar.")

        engine = get_engine()
        if not engine:
            raise HTTPException(status_code=500, detail="Sin conexión a platform_db.")

        await log_manager.broadcast(
            f"[Monitor IA] Ejecutando {len(commands)} sentencia(s) SQL aprobadas por el revisor...",
            "info",
            "monitor",
        )
        executed = []
        try:
            with engine.begin() as conn:
                for sql in commands:
                    res = conn.execute(text(sql))
                    executed.append({"sql": sql, "rowcount": res.rowcount})
            await log_manager.broadcast("[Monitor IA] SQL ejecutado y confirmado (COMMIT).", "success", "monitor")
            return {"success": True, "action": "run_sql", "executed": executed}
        except Exception as exc:
            await log_manager.broadcast(f"[Monitor IA] Error SQL (ROLLBACK): {exc}", "error", "monitor")
            raise HTTPException(status_code=500, detail=f"Error ejecutando SQL: {exc}")

    elif action == "fix_sqlite_and_clean":
        cols = [c.strip() for c in (payload.sqlite_columns_to_review or []) if c and c.strip()]
        drop_cols = [c.strip() for c in (payload.sqlite_drop_columns or []) if c and c.strip()]
        targets = [t.strip() for t in (payload.sqlite_targets or []) if t and t.strip()]
        anoms = [a.strip() for a in (payload.anomaly_cleanup_paths or []) if a and a.strip()]
        if not cols and not drop_cols and not anoms:
            raise HTTPException(
                status_code=400,
                detail="Debes indicar columnas para columns_to_review, columnas a eliminar (B.5) o una carpeta de anomalía a limpiar.",
            )

        local_sqlites = find_local_sqlite_files(cfg.get("new_repo", ""), payload.robot_code or "") if (cols or drop_cols) else []
        await log_manager.broadcast(
            f"[Monitor IA] Ejecutando reparación SQLite (cols={cols or 'sin cambios'}, drop={drop_cols or 'ninguna'}) y limpieza ({len(anoms)} anomalía(s))...",
            "info",
            "monitor",
        )
        res = await asyncio.to_thread(
            update_sqlite_columns_to_review,
            cfg,
            targets if (cols or drop_cols) else [],
            cols,
            anoms,
            local_sqlites,
            drop_cols,
        )
        if res.get("errors"):
            await log_manager.broadcast(
                f"[Monitor IA] Advertencias/errores en SQLite/limpieza: {res['errors']}", "warning", "monitor"
            )
        else:
            await log_manager.broadcast(
                f"[Monitor IA] SQLite actualizados ({len(res['remote_updated'])} remotos, {len(res['local_updated'])} locales) y {len(res['cleaned_dirs'])} carpeta(s) eliminada(s).",
                "success",
                "monitor",
            )
        return {"success": len(res.get("errors", [])) == 0 or bool(res.get("remote_updated")), "action": "fix_sqlite_and_clean", **res}

    elif action == "trigger_dag":
        dag_id = (payload.dag_id or "").strip()
        if not dag_id:
            raise HTTPException(status_code=400, detail="Falta dag_id para disparar el DAG en Airflow.")

        await log_manager.broadcast(
            f"[Monitor IA] Disparando DAG {dag_id} con conf={payload.dag_conf or {}}...", "info", "monitor"
        )
        trig = await asyncio.to_thread(
            trigger_dag_on_server,
            host=cfg.get("ssh_host", "10.0.0.16"),
            port=int(cfg.get("ssh_port", 22)),
            username=cfg.get("ssh_user", "datax-pds"),
            password=cfg.get("ssh_pass") or None,
            dag_id=dag_id,
            conf=payload.dag_conf or {},
        )
        for line in trig.get("logs", []):
            await log_manager.broadcast(line, "info" if trig.get("success") else "error", "monitor")
        if not trig.get("success"):
            raise HTTPException(status_code=500, detail=trig.get("output", "Error al disparar DAG"))
        return {"success": True, "action": "trigger_dag", "output": trig.get("output", "")}

    elif action == "save_code":
        code_patch = (payload.code_patch or "").strip()
        target_path = (payload.target_file_path or "").strip()
        if not code_patch:
            raise HTTPException(status_code=400, detail="El código propuesto está vacío.")

        if payload.robot_type == "conversion":
            ok_rule, rule_msg = validate_two_methods_rule(code_patch)
            if not ok_rule:
                raise HTTPException(status_code=400, detail=f"Guardrail fallido: {rule_msg}")

        if not target_path and payload.robot_code:
            target_path = find_local_robot_file(
                cfg.get("new_repo", ""), payload.robot_code, payload.robot_type or "unknown"
            ) or ""

        if not target_path:
            raise HTTPException(
                status_code=400,
                detail="No se pudo determinar la ruta destino del robot en NEW_REPO_PATH.",
            )

        os.makedirs(os.path.dirname(target_path), exist_ok=True)
        backup_path = ""
        if os.path.isfile(target_path):
            backup_path = f"{target_path}.bak"
            shutil.copy2(target_path, backup_path)

        with open(target_path, "w", encoding="utf-8") as f:
            f.write(code_patch + "\n")

        # Subir también vía SSH al servidor remoto y copiar al contenedor airflow-worker si hay SSH
        remote_deployed = False
        remote_deploy_msg = ""
        ssh_host = (cfg.get("ssh_host") or "").strip()
        new_repo = (cfg.get("new_repo") or "").strip()
        if ssh_host and new_repo:
            try:
                rel_path = os.path.relpath(target_path, new_repo).replace("\\", "/")
                if not rel_path.startswith(".."):
                    remote_base = cfg.get("remote_base_path") or "/home/datax-pds/datax/data-processing-platform-dev"
                    remote_file = f"{remote_base}/{rel_path}"
                    import paramiko
                    client = paramiko.SSHClient()
                    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
                    pw = cfg.get("ssh_pass") or None
                    client.connect(
                        hostname=ssh_host,
                        port=int(cfg.get("ssh_port", 22)),
                        username=cfg.get("ssh_user", "datax-pds"),
                        password=pw,
                        timeout=8,
                        look_for_keys=True if not pw else False,
                    )
                    client.exec_command(f"mkdir -p '{os.path.dirname(remote_file)}'")
                    sftp = client.open_sftp()
                    sftp.put(target_path, remote_file)
                    sftp.close()
                    client.exec_command(
                        f"docker cp '{remote_file}' 'data-processing-platform-dev-airflow-worker-1:/opt/airflow/{rel_path}' || true"
                    )
                    client.close()
                    remote_deployed = True
                    remote_deploy_msg = f" y sincronizado en {remote_file}"
            except Exception as exc:
                remote_deploy_msg = f" (aviso SSH: {exc})"

        await log_manager.broadcast(
            f"[Monitor IA] Parche guardado en {target_path}{remote_deploy_msg} (backup: {os.path.basename(backup_path) if backup_path else 'nuevo'})",
            "success",
            "monitor",
        )
        return {
            "success": True,
            "action": "save_code",
            "saved_path": target_path,
            "backup_path": backup_path,
            "remote_deployed": remote_deployed,
        }

    elif action == "update_taiga":
        if not payload.ref:
            raise HTTPException(status_code=400, detail="Falta el número de referencia (ref) de Taiga.")

        client = _build_taiga_client(payload.project_slug)
        ok, msg, detail = await asyncio.to_thread(client.get_story_detail, payload.ref)
        if not ok:
            raise HTTPException(status_code=404, detail=msg)

        ok_upd, upd_msg, _ = await asyncio.to_thread(
            client.update_story,
            detail["id"],
            detail.get("version", 1),
            payload.taiga_status_id,
            payload.taiga_comment or None,
        )
        if not ok_upd:
            raise HTTPException(status_code=400, detail=upd_msg)

        await log_manager.broadcast(
            f"[Monitor IA] Ticket #{payload.ref} actualizado en Taiga.", "success", "monitor"
        )
        return {"success": True, "action": "update_taiga", "message": upd_msg}

    raise HTTPException(status_code=400, detail=f"Acción no soportada: {action}")
