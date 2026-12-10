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


class AutoResolveRequest(BaseModel):
    ref: int
    project_slug: Optional[str] = DEFAULT_MONITOR_PROJECT_SLUG
    extra_logs: Optional[str] = ""
    analysis: Optional[Dict[str, Any]] = None
    auto_close_taiga: bool = False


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


def _unc_to_linux(path_str: str) -> str:
    if not path_str:
        return ""
    norm = path_str.replace("\\", "/")
    for marker in ("downloaded_files/", "data_process/"):
        idx = norm.find(marker)
        if idx != -1:
            return "/mnt/datos1/" + norm[idx:]
    return path_str


def _enrich_dag_conf(analysis: Dict[str, Any], db_ctx: Dict[str, Any], remote_ev: Dict[str, Any], engine) -> None:
    """Completa dag_trigger.conf con file/id_download (para C_...) o conversion_path (para M_...) desde platform_db."""
    dag_trig = analysis.setdefault("dag_trigger", {})
    dag_id = (dag_trig.get("dag_id") or "").strip()
    conf = dag_trig.setdefault("conf", {})
    if not isinstance(conf, dict):
        conf = {}
        dag_trig["conf"] = conf
    code = (analysis.get("robot_code") or (db_ctx.get("report") or {}).get("code") or "").strip()
    if code and not conf.get("code"):
        conf["code"] = code

    if dag_id.startswith("C_"):
        id_file = (db_ctx.get("report") or {}).get("id_file")
        if engine and id_file and (not conf.get("file") or not conf.get("id_download")):
            try:
                with engine.connect() as conn:
                    dl = conn.execute(
                        text("SELECT id_download, path FROM download WHERE id_file = :f ORDER BY id_download DESC LIMIT 1"),
                        {"f": int(id_file)},
                    ).mappings().first()
                    if dl:
                        if not conf.get("file") and dl.get("path"):
                            conf["file"] = _unc_to_linux(str(dl["path"]))
                        if not conf.get("id_download"):
                            conf["id_download"] = int(dl["id_download"])
            except Exception:
                pass
        if not conf.get("file") and (remote_ev or {}).get("latest_source_file"):
            conf["file"] = remote_ev["latest_source_file"]
        if not conf.get("id_download"):
            conf["id_download"] = 1
    elif dag_id.startswith("M_"):
        if not conf.get("conversion_path"):
            ref_path = (db_ctx.get("report") or {}).get("converted_report_path") or ""
            targets = (remote_ev or {}).get("sqlite_targets") or []
            conf["conversion_path"] = _unc_to_linux(ref_path) or (targets[-1] if targets else "")
        if not conf.get("id_conversion"):
            conf["id_conversion"] = 1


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
        cfg=cfg,
        engine=get_engine(),
    )

    if not result.get("success"):
        await log_manager.broadcast(
            f"[Monitor IA] Error en análisis: {result.get('error')}", "error", "monitor"
        )
        raise HTTPException(status_code=500, detail=result.get("error", "Error analizando incidente"))

    analysis = result["analysis"]
    _enrich_dag_conf(analysis, db_ctx, remote_ev, get_engine())
    trace_len = len(result.get("agent_trace") or [])
    await log_manager.broadcast(
        f"[Monitor IA] Diagnóstico listo ({result.get('model_used')}, {trace_len} consulta(s) de herramientas): "
        f"[{analysis.get('category')}] {analysis.get('category_label')}",
        "success",
        "monitor",
    )
    return result


@router.post("/auto-resolve")
async def auto_resolve_ticket(payload: AutoResolveRequest):
    """Ejecuta de extremo a extremo la resolución del incidente (SQLite + Limpieza + SQL + Código SSH + Trigger DAG + Verificación)."""
    cfg = get_current_config()
    engine = get_engine()
    detail_data = await get_monitor_ticket_detail(payload.ref, payload.project_slug or DEFAULT_MONITOR_PROJECT_SLUG)
    ticket = detail_data["ticket"]
    db_ctx = detail_data["db_context"]
    remote_ev = detail_data["remote_evidence"]
    local_robot = detail_data["local_robot"]

    analysis = payload.analysis
    if not analysis:
        analyze_res = await analyze_ticket(
            AnalyzeTicketRequest(
                ref=payload.ref,
                project_slug=payload.project_slug,
                extra_logs=payload.extra_logs,
            )
        )
        analysis = analyze_res["analysis"]
    else:
        _enrich_dag_conf(analysis, db_ctx, remote_ev, engine)

    robot_code = (analysis.get("robot_code") or ticket.get("robot_code") or "").strip()
    country = (ticket.get("country") or "BO").upper()
    steps_executed: List[Dict[str, Any]] = []

    # 1. Reparación SQLite + Limpieza de anomalías
    cols = [c.strip() for c in (analysis.get("sqlite_columns_to_review") or []) if c and c.strip()]
    drop_cols = [c.strip() for c in (analysis.get("sqlite_drop_columns") or []) if c and c.strip()]
    targets = [t.strip() for t in (analysis.get("sqlite_targets") or remote_ev.get("sqlite_targets") or []) if t and t.strip()]
    anoms = [a.strip() for a in (analysis.get("anomaly_cleanup_paths") or remote_ev.get("anomaly_dirs") or []) if a and a.strip()]
    if cols or drop_cols or anoms:
        sqlite_res = await execute_validated_action(
            ExecuteActionRequest(
                action="fix_sqlite_and_clean",
                ref=payload.ref,
                project_slug=payload.project_slug,
                robot_code=robot_code,
                sqlite_columns_to_review=cols,
                sqlite_drop_columns=drop_cols,
                sqlite_targets=targets,
                anomaly_cleanup_paths=anoms,
            )
        )
        steps_executed.append({"step": "fix_sqlite_and_clean", **sqlite_res})

    # 2. SQL en platform_db
    sqls = [s.strip() for s in (analysis.get("sql_commands") or []) if s and s.strip()]
    if sqls:
        sql_res = await execute_validated_action(
            ExecuteActionRequest(
                action="run_sql",
                ref=payload.ref,
                project_slug=payload.project_slug,
                sql_commands=sqls,
            )
        )
        steps_executed.append({"step": "run_sql", **sql_res})

    # 3. Parche de código + despliegue SSH si aplica
    code_patch = (analysis.get("code_patch") or "").strip()
    if analysis.get("severity") == "code_fix" and code_patch:
        code_res = await execute_validated_action(
            ExecuteActionRequest(
                action="save_code",
                ref=payload.ref,
                project_slug=payload.project_slug,
                robot_code=robot_code,
                robot_type=analysis.get("robot_type") or ticket.get("process_type") or "unknown",
                target_file_path=local_robot.get("path") or "",
                code_patch=code_patch,
            )
        )
        steps_executed.append({"step": "save_code", **code_res})

    # 4. Re-disparo en Airflow
    dag_trig = analysis.get("dag_trigger") or {}
    dag_id = (dag_trig.get("dag_id") or "").strip()
    dag_conf = dag_trig.get("conf") or {}
    if dag_id and analysis.get("recommended_action") != "ignore_close":
        trig_res = await execute_validated_action(
            ExecuteActionRequest(
                action="trigger_dag",
                ref=payload.ref,
                project_slug=payload.project_slug,
                dag_id=dag_id,
                dag_conf=dag_conf,
            )
        )
        steps_executed.append({"step": "trigger_dag", **trig_res})

        # 5. Polling breve (hasta ~35s) esperando actualización en platform_db
        prev_conv = (db_ctx.get("report") or {}).get("converted_to")
        await log_manager.broadcast(
            f"[Monitor IA] Esperando ejecución de {dag_id} en Airflow para verificar 4 superficies...",
            "info",
            "monitor",
        )
        for _ in range(7):
            await asyncio.sleep(5)
            ver = await verify_incident_surfaces(robot_code, country)
            rep = ver.get("platform_db") or {}
            if rep.get("converted_to") and rep.get("converted_to") != prev_conv:
                break

    # 6. Verificación final de 4 superficies
    verification = await verify_incident_surfaces(robot_code, country)
    await log_manager.broadcast(
        f"[Monitor IA] Auto-resolución finalizada para {robot_code}: "
        f"converted_to={(verification.get('platform_db') or {}).get('converted_to')}, "
        f"migrated_to={(verification.get('platform_db') or {}).get('migrated_to')}, "
        f"excepciones={verification.get('conversion_exceptions_count')}",
        "success",
        "monitor",
    )

    if payload.auto_close_taiga and verification.get("conversion_exceptions_count", 1) == 0:
        try:
            client = _build_taiga_client(payload.project_slug)
            ok_p, _, _ = await asyncio.to_thread(client.get_project_info)
            if ok_p:
                sts = await asyncio.to_thread(client.get_statuses)
                done_st = next(
                    (s for s in sts if "done" in (s.get("name") or "").lower() or s.get("is_closed")),
                    None,
                )
                if done_st:
                    t_res = await execute_validated_action(
                        ExecuteActionRequest(
                            action="update_taiga",
                            ref=payload.ref,
                            project_slug=payload.project_slug,
                            taiga_status_id=done_st["id"],
                            taiga_comment=analysis.get("taiga_comment") or "Resuelto automáticamente por Monitor IA.",
                        )
                    )
                    steps_executed.append({"step": "update_taiga", **t_res})
        except Exception as exc:
            steps_executed.append({"step": "update_taiga", "success": False, "error": str(exc)})

    return {
        "success": True,
        "analysis": analysis,
        "steps_executed": steps_executed,
        "verification": verification,
    }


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
