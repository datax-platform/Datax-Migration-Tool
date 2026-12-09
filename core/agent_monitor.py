"""
Agente de Monitoreo y Auto-Reparación Asistida por IA (Human-in-the-Loop) para DATAX Platform.
Recolecta evidencia real de las 4 fuentes de verdad:
1. Taiga Kanban (airflow-dags-maintenance-hub)
2. PostgreSQL (platform_db y DATA_DB_<PAIS>)
3. Servidor Remoto vía SSH (SQLites en /mnt/datos1/data_process, carpetas __*, logs de Airflow)
4. Código fuente local en NEW_REPO_PATH
"""

import os
import re
import ast
import json
import sqlite3
import requests
import paramiko
from typing import Dict, Any, List, Optional, Tuple
from sqlalchemy import text

from core.config import DEFAULT_GEMINI_API_KEY
from core.agent_analyzer import get_available_gemini_models, RETIRED_GEMINI_MODELS
from core.token_tracker import extract_usage_from_response, record_token_usage


PLAYBOOK_SYSTEM_PROMPT = """Eres el Agente Senior de Mantenimiento y SRE de DATAX Platform.
Analizas incidentes de Taiga junto con evidencia REAL de `platform_db`, comparación de SQLites (Referencia vs Anomalía `__report_structure_change`), logs de Airflow y código del robot.
Tu diagnóstico y propuesta serán VALIDADOS por un revisor humano antes de ejecutarse.

Clasifica el incidente estrictamente según la Taxonomía Oficial DATAX:

### Categoría A: Falsos Positivos (NO requieren cambios de código)
- A.1: Bifurcación a `notify_extraction_error` con `no_updates` ("The report's date (...) is not after the specified date (...)"). Acción: Ignorar / cerrar alerta.

### Categoría B: Incidentes de Metadata, SQLite y Configuración (Reparación Determinística)
- B.1: `ValueError: Unsupported File Format` -> `file_extension` en `platform_db.report` está NULL o vacío `''`. SQL: `UPDATE report SET file_extension = 'sqlite' WHERE code = '<CODE>' AND (file_extension IS NULL OR file_extension = '');` + limpiar `conversion_exceptions`.
- B.2: `ModuleNotFoundError: No module named 'models.conversion.C_..._02'` -> registros fantasma con `"isActive" = true` en `platform_db.report`. SQL: desactivar `id_report` fantasma y limpiar `conversion_exceptions`.
- B.3: Falso "Structure Change" por `no such table: columns_to_review` en SQLite histórico.
- B.4: Falso "Structure Change" por columnas de alta cardinalidad, secuencias o entidades dinámicas:
  * REGLA CRÍTICA PARA B.4: Inspecciona los valores reales de `nv1..nvN` en el SQLite de Referencia vs el SQLite de Anomalía (`remote_evidence`).
  * TODA columna que represente rankings/posiciones (`1..199`), semanas (`46, 47`), fechas, países, equipos, cooperativas, bancos, agencias o catálogos vivos que crecen con el tiempo **DEBE EXCLUIRSE** de `columns_to_review`.
  * Conserva en `sqlite_columns_to_review` ÚNICAMENTE los niveles estructurales/métricos fijos (por ejemplo, si `nv1` es ranking y `nv2` es país que también crece cuando entran nuevos países/equipos, y `nv4` son las métricas fijas `['Último Resultado +/-', 'Puntos', None]`, entonces `sqlite_columns_to_review` DEBE ser `["nv4"]`).
  * Además incluye el SQL para limpiar el registro fallido en `platform_db.conversion` (NOTA: la columna PK de `report` se llama `id_report`, NUNCA `id`, ej: `DELETE FROM conversion WHERE id_report = (SELECT id_report FROM report WHERE code = '<CODE>') AND report_structure_change IS NOT NULL;`).
- B.5: SQLite de referencia desactualizado frente a nueva versión del robot `.py` (ej. el SQLite histórico tiene columna `nv5` que el nuevo robot ya no extrae, o le falta una columna):
  * Si el SQLite de referencia tiene columnas obsoletas (ej. `nv5`), indícalas en `sqlite_drop_columns: ["nv5"]`, pon las columnas jerárquicas vigentes en `sqlite_columns_to_review` (ej. `["nv1", "nv2", "nv3", "nv4"]`), incluye el SQLite de referencia en `sqlite_targets`, las carpetas `__*` en `anomaly_cleanup_paths`, y el `DELETE FROM conversion ... AND report_structure_change IS NOT NULL;` en `sql_commands`.

### Categoría C: Fallos de Código por Cambios en la Fuente (Reparación con IA)
- C.1: Cambio `.xls` -> `.xlsx` (`XLRDError` / `odfpy`).
- C.2: Migración de portal web / Timeout de Playwright -> `Download_Base` con `requests` + `BeautifulSoup`.
- C.3: Desajuste de fechas de corte ("Saldos a fin de mes" vs día `01`, rezago 29/30 días `LAGGED_CONV`) -> `calendar.monthrange`.
- C.4: Cortes fijos de columnas en PDF (`COLUMN_GAPS` / `IndexError`) -> `extract_words()` y `x0`.
- C.5: Colisión de patrones en anclas de Excel (`Length mismatch` / texto en `valor`).

### GUARDRAILS OBLIGATORIOS si propones código Python (`code_patch`):
1. Para robots de Conversión (`C_...` o `D_..._XX`): **REGLA ESTRICTA DE 2 MÉTODOS**. La clase solo puede tener `extraction(...)` y `validate_data_results(...)`. Prohibido `__init__` y `self._...`. Toda función auxiliar va ANIDADA dentro de `extraction()`.
2. Prohibido hardcodear listas de cuentas/rubros; usar celdas pivote.

### REGLA OBLIGATORIA PARA `dag_trigger`:
- Para conversión (`C_<PAIS>_<ID>`): `conf` DEBE incluir `{"file": "<latest_source_file de remote_evidence>", "code": "<SUBREPORTE D_..._01>", "id_download": 1}`. Nunca uses `C_...` en `conf.code`.
- Para migración (`M_<PAIS>_<ID>`): `conf` DEBE incluir `{"code": "<SUBREPORTE D_..._01>", "conversion_path": "<último .sqlite>", "id_conversion": 1}`.

RESPONDE ÚNICAMENTE CON UN OBJETO JSON VÁLIDO:
{
  "category": "A.1 | B.1 | B.2 | B.3 | B.4 | B.5 | C.1 | C.2 | C.3 | C.4 | C.5 | OTHER",
  "category_label": "Nombre corto de la categoría",
  "severity": "false_positive | metadata_fix | code_fix | manual_review",
  "robot_code": "Código exacto del subreporte (ej: D_BO_000000271_01)",
  "robot_type": "conversion | download | migration | unknown",
  "confidence": 0.95,
  "root_cause": "Explicación precisa basada en los datos reales (incluyendo comparación de nv1..nvN si es B.4/B.5).",
  "evidence_used": ["Lista de evidencias reales observadas"],
  "recommended_action": "ignore_close | run_sql | fix_sqlite_and_clean | patch_code | manual_investigation",
  "sql_commands": ["Sentencias SQL exactas para platform_db (ej. limpiar conversion / conversion_exceptions / update report)"],
  "sqlite_columns_to_review": ["Lista exacta de columnas nvX fijas para B.3/B.4/B.5, ej: ['nv4'], o [] si no aplica"],
  "sqlite_drop_columns": ["Columnas obsoletas a eliminar del SQLite de referencia en B.5, ej: ['nv5'], o []"],
  "sqlite_targets": ["Rutas completas de los SQLite remotos a actualizar en /mnt/datos1/data_process/..."],
  "anomaly_cleanup_paths": ["Rutas completas de carpetas __* a eliminar en /mnt/datos1/data_process/..."],
  "dag_trigger": {
    "dag_id": "Ej: C_BO_000000271 o vacío si no aplica",
    "conf": {"file": "<ruta archivo fuente si aplica>", "code": "Ej: D_BO_000000271_01", "id_download": 1}
  },
  "code_patch": "Código Python completo si severity == 'code_fix', sino ''",
  "code_patch_summary": "Resumen del cambio en código si aplica",
  "verification_checklist": [
    "Airflow: tareas D/C/M en success",
    "platform_db.report: converted_to == migrated_to == downloaded_to",
    "DATA_DB: registros de última fecha presentes",
    "Taiga: cerrar ticket a Done"
  ],
  "taiga_comment": "Comentario técnico sugerido en español para publicar en Taiga.",
  "needs_more_evidence": "Qué dato falta si aplica, o ''"
}"""


def extract_incident_identifiers(subject: str, description: str, comments: List[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Extrae código de robot, DAG, país y tipo de proceso desde el título, descripción y comentarios."""
    combined = f"{subject}\n{description or ''}"
    if comments:
        combined += "\n" + "\n".join(c.get("comment", "") for c in comments)

    all_codes = re.findall(r"\b([DCM]_[A-Z]{2}_\d+(?:_\d+)?)\b", combined)
    # Priorizar subreporte explícito D_XX_NNN_NN sobre códigos padre C_XX_NNN / M_XX_NNN
    subreport_codes = [c for c in all_codes if c.startswith("D_") and len(c.split("_")) >= 4]
    robot_code = subreport_codes[0] if subreport_codes else (all_codes[0] if all_codes else "")

    country = "BO"
    process_type = "unknown"
    d_folder = ""
    c_dag = ""
    base_num = ""
    if robot_code:
        parts = robot_code.split("_")
        if len(parts) >= 2:
            country = parts[1].upper()
        if len(parts) >= 3:
            base_num = parts[2]
            d_folder = f"D_{country}_{base_num}"
            c_dag = f"C_{country}_{base_num}"
        if robot_code.startswith("D_") and len(parts) == 3:
            process_type = "download"
        elif robot_code.startswith("C_") or (robot_code.startswith("D_") and len(parts) >= 4):
            process_type = "conversion"
        elif robot_code.startswith("M_"):
            process_type = "migration"

    dag_match = re.search(r"dag_id[=:\s]+([A-Za-z0-9_.-]+)", combined, re.IGNORECASE)
    task_match = re.search(r"task_id[=:\s]+([A-Za-z0-9_.-]+)", combined, re.IGNORECASE)
    run_match = re.search(r"run_id[=:\s]+([A-Za-z0-9_:T.+%-]+)", combined, re.IGNORECASE)

    return {
        "robot_code": robot_code,
        "base_code": d_folder,
        "country": country,
        "process_type": process_type,
        "d_folder": d_folder,
        "dag_id": dag_match.group(1) if dag_match else c_dag,
        "task_id": task_match.group(1) if task_match else "",
        "run_id": run_match.group(1) if run_match else "",
    }


def find_local_robot_file(new_repo: str, robot_code: str, process_type: str = "unknown") -> Optional[str]:
    """Busca el archivo .py del robot en el repositorio V2 local."""
    if not new_repo or not os.path.isdir(new_repo) or not robot_code:
        return None

    parts = robot_code.split("_")
    base_conv = f"C_{parts[1]}_{parts[2]}" if len(parts) >= 3 else robot_code
    base_dl = f"D_{parts[1]}_{parts[2]}" if len(parts) >= 3 else robot_code

    candidates = [
        os.path.join(new_repo, "models", "conversion", base_conv, f"{robot_code}.py"),
        os.path.join(new_repo, "models", "conversion", robot_code, f"{robot_code}.py"),
        os.path.join(new_repo, "models", "conversion", f"{robot_code}.py"),
        os.path.join(new_repo, "models", "download", base_dl, f"{robot_code}.py"),
        os.path.join(new_repo, "models", "download", robot_code, f"{robot_code}.py"),
        os.path.join(new_repo, "models", "download", f"{robot_code}.py"),
        os.path.join(new_repo, "models", "migration", robot_code, f"{robot_code}.py"),
        os.path.join(new_repo, "models", "migration", f"{robot_code}.py"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path

    # Fallback: si llegó código padre C_XX_NNN o M_XX_NNN, buscar D_XX_NNN_*.py en C_XX_NNN
    if len(parts) >= 3:
        conv_dir = os.path.join(new_repo, "models", "conversion", base_conv)
        if os.path.isdir(conv_dir):
            py_files = sorted(
                f for f in os.listdir(conv_dir)
                if f.startswith(f"D_{parts[1]}_{parts[2]}_") and f.endswith(".py")
            )
            if py_files:
                return os.path.join(conv_dir, py_files[0])
    return None


def find_local_sqlite_files(new_repo: str, robot_code: str) -> List[str]:
    """Busca archivos .sqlite locales asociados al robot en NEW_REPO_PATH."""
    if not new_repo or not os.path.isdir(new_repo) or not robot_code:
        return []
    parts = robot_code.split("_")
    base_conv = f"C_{parts[1]}_{parts[2]}" if len(parts) >= 3 else robot_code
    search_dirs = [
        os.path.join(new_repo, "models", "conversion", base_conv),
        os.path.join(new_repo, "output"),
        os.path.join(".", "output"),
    ]
    found = []
    for d in search_dirs:
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            if f.endswith(".sqlite") and robot_code in f:
                found.append(os.path.join(d, f))
    return found


def collect_db_context(engine, robot_code: str) -> Dict[str, Any]:
    """Consulta platform_db.report y excepciones activas para el código de robot (soporta códigos padre C_/M_)."""
    if not engine or not robot_code:
        return {"connected": False, "report": None, "exceptions": [], "resolved_code": robot_code}

    result: Dict[str, Any] = {"connected": True, "report": None, "exceptions": [], "resolved_code": robot_code}
    try:
        with engine.connect() as conn:
            row = conn.execute(
                text(
                    'SELECT id_report, code, file_extension, "isActive", compare_dates, '
                    "converted_to, migrated_to, converted_report_path, id_file "
                    "FROM report WHERE code = :code LIMIT 1"
                ),
                {"code": robot_code},
            ).mappings().first()

            # Si no coincide exactamente (ej. C_BO_000000271), buscar subreportes D_BO_000000271_%
            if not row:
                parts = robot_code.split("_")
                if len(parts) >= 3:
                    prefix = f"D_{parts[1]}_{parts[2]}_%"
                    sub_rows = conn.execute(
                        text(
                            'SELECT id_report, code, file_extension, "isActive", compare_dates, '
                            "converted_to, migrated_to, converted_report_path, id_file "
                            'FROM report WHERE code LIKE :prefix ORDER BY "isActive" DESC, code ASC'
                        ),
                        {"prefix": prefix},
                    ).mappings().all()
                    if sub_rows:
                        row = sub_rows[0]
                        result["subreports"] = [r["code"] for r in sub_rows]

            if row:
                result["resolved_code"] = row["code"]
                result["report"] = {k: str(v) if v is not None else None for k, v in dict(row).items()}
                id_rep = row.get("id_report")
                try:
                    ex_rows = conn.execute(
                        text(
                            "SELECT * FROM conversion_exceptions WHERE id_report = :id_rep "
                            "ORDER BY 1 DESC LIMIT 5"
                        ),
                        {"id_rep": id_rep},
                    ).mappings().all()
                    result["exceptions"] = [
                        {k: str(v) if v is not None else None for k, v in dict(r).items()}
                        for r in ex_rows
                    ]
                except Exception:
                    pass
    except Exception as exc:
        result["error"] = str(exc)
    return result


def _open_ssh(cfg: Dict[str, Any], timeout: int = 6) -> paramiko.SSHClient:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    password = cfg.get("ssh_pass") or None
    client.connect(
        hostname=cfg.get("ssh_host", "10.0.0.16"),
        port=int(cfg.get("ssh_port", 22)),
        username=cfg.get("ssh_user", "datax-pds"),
        password=password,
        timeout=timeout,
        look_for_keys=True if not password else False,
    )
    return client


def collect_remote_evidence(cfg: Dict[str, Any], ident: Dict[str, Any], db_context: Dict[str, Any]) -> Dict[str, Any]:
    """
    Inspecciona vía SSH el servidor remoto (10.0.0.16):
    - SQLite de referencia (converted_report_path y base .sqlite)
    - Carpetas de anomalía (__report_structure_change, __unextractable_report, __corrupted_file)
    - Comparación de columnas nv1..nvN y columns_to_review entre Referencia y Anomalía
    - Último log de Airflow si existe
    """
    ssh_host = cfg.get("ssh_host")
    if not ssh_host or not ident.get("d_folder"):
        return {"available": False, "reason": "Sin SSH o código de carpeta"}

    country = ident.get("country", "BO")
    d_folder = ident.get("d_folder", "")
    robot_code = ident.get("robot_code", "")
    dag_id = ident.get("dag_id", "")
    ref_sqlite_path = (db_context.get("report") or {}).get("converted_report_path") or ""
    if ref_sqlite_path.startswith("\\\\") or "data_process\\" in ref_sqlite_path:
        norm = ref_sqlite_path.replace("\\", "/")
        idx = norm.find("data_process/")
        if idx != -1:
            ref_sqlite_path = "/mnt/datos1/" + norm[idx:]
    remote_dir = f"/mnt/datos1/data_process/{country}/{d_folder}"

    remote_py = f"""
import os, glob, json, sqlite3

remote_dir = {json.dumps(remote_dir)}
ref_path = {json.dumps(ref_sqlite_path)}
robot_code = {json.dumps(robot_code)}
dag_id = {json.dumps(dag_id)}

def inspect_sqlite(path):
    info = {{"path": path, "exists": os.path.isfile(path)}}
    if not info["exists"]:
        return info
    try:
        conn = sqlite3.connect(path)
        cur = conn.cursor()
        tables = [r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        info["tables"] = tables
        if "columns_to_review" in tables:
            cols_rev = [r[0] for r in cur.execute("SELECT * FROM columns_to_review").fetchall()]
            info["columns_to_review"] = cols_rev
        data_tbl = "data_melted" if "data_melted" in tables else (tables[0] if tables else None)
        if data_tbl:
            cols = [d[1] for d in cur.execute(f"PRAGMA table_info('{{data_tbl}}')").fetchall()]
            info["columns"] = cols
            info["row_count"] = cur.execute(f"SELECT COUNT(*) FROM '{{data_tbl}}'").fetchone()[0]
            if "fecha" in cols:
                info["max_fecha"] = cur.execute(f"SELECT MAX(fecha) FROM '{{data_tbl}}'").fetchone()[0]
            nv_stats = {{}}
            for c in cols:
                if c.startswith("nv"):
                    cnt = cur.execute(f"SELECT COUNT(DISTINCT [{{c}}]) FROM '{{data_tbl}}'").fetchone()[0]
                    samples = [r[0] for r in cur.execute(f"SELECT DISTINCT [{{c}}] FROM '{{data_tbl}}' LIMIT 10").fetchall()]
                    nv_stats[c] = {{"distinct_count": cnt, "samples": samples}}
            info["nv_stats"] = nv_stats
        conn.close()
    except Exception as e:
        info["error"] = str(e)
    return info

out = {{
    "remote_dir": remote_dir,
    "dir_exists": os.path.isdir(remote_dir),
    "anomaly_dirs": [],
    "sqlite_targets": [],
    "latest_source_file": "",
    "reference_sqlite": None,
    "anomaly_sqlite": None,
    "schema_diff": None,
    "airflow_log_tail": "",
}}

if out["dir_exists"]:
    found_sqlites = []
    found_sources = []
    source_exts = (".xlsx", ".xls", ".xlsm", ".pdf", ".csv", ".zip", ".ods")
    for root, dirs, files in os.walk(remote_dir):
        anom_subdirs = [d for d in sorted(dirs) if "__" in d]
        for ad in anom_subdirs:
            out["anomaly_dirs"].append(os.path.join(root, ad))
        dirs[:] = [d for d in sorted(dirs) if "__" not in d]
        for fname in sorted(files):
            fpath = os.path.join(root, fname)
            low = fname.lower()
            if low.endswith(".sqlite"):
                if not robot_code or robot_code in fname or os.path.basename(remote_dir) in fname:
                    found_sqlites.append(fpath)
            elif low.endswith(source_exts):
                found_sources.append(fpath)

    found_sqlites = sorted(set(found_sqlites))
    if found_sources:
        out["latest_source_file"] = sorted(found_sources)[-1]

    base_sqlite = os.path.join(remote_dir, f"{{robot_code}}.sqlite")
    if os.path.isfile(base_sqlite) and base_sqlite not in found_sqlites:
        found_sqlites.insert(0, base_sqlite)
    if ref_path and os.path.isfile(ref_path) and ref_path not in found_sqlites:
        found_sqlites.append(ref_path)

    out["sqlite_targets"] = found_sqlites[-5:]
    primary_ref = ref_path if (ref_path and os.path.isfile(ref_path)) else (found_sqlites[-1] if found_sqlites else "")
    if primary_ref:
        out["reference_sqlite"] = inspect_sqlite(primary_ref)

    anom_sqlites = []
    for ad in out["anomaly_dirs"]:
        if "report_structure_change" in os.path.basename(ad):
            anom_sqlites.extend(glob.glob(os.path.join(ad, "*.sqlite")))
    if anom_sqlites:
        out["anomaly_sqlite"] = inspect_sqlite(sorted(anom_sqlites)[-1])

    if out["reference_sqlite"] and out["anomaly_sqlite"]:
        ref_cols = out["reference_sqlite"].get("columns") or []
        anom_cols = out["anomaly_sqlite"].get("columns") or []
        if ref_cols or anom_cols:
            out["schema_diff"] = {{
                "only_in_reference": [c for c in ref_cols if c not in anom_cols],
                "only_in_anomaly": [c for c in anom_cols if c not in ref_cols],
                "reference_columns": ref_cols,
                "anomaly_columns": anom_cols,
            }}

# Buscar último log de Airflow en host o dentro del contenedor airflow-worker
if dag_id:
    log_patterns = [
        f"/opt/airflow/logs/dag_id={{dag_id}}/*/task_id=structure_review/*.log",
        f"/opt/airflow/logs/dag_id={{dag_id}}/*/task_id=extraction/*.log",
        f"/opt/airflow/logs/dag_id={{dag_id}}/*/*/*.log",
    ]
    found_logs = []
    for pat in log_patterns:
        found_logs = sorted(glob.glob(pat))
        if found_logs:
            break
    if found_logs:
        try:
            with open(found_logs[-1], "r", encoding="utf-8", errors="ignore") as lf:
                lines = lf.readlines()
            out["airflow_log_tail"] = "".join(lines[-60:])
        except Exception:
            pass
    else:
        import subprocess
        try:
            inner = f"f=$(find /opt/airflow/logs/dag_id={{dag_id}} -name '*.log' 2>/dev/null | sort | tail -n 1); [ -n \\\"$f\\\" ] && tail -n 60 \\\"$f\\\""
            proc = subprocess.run(
                ["docker", "exec", "data-processing-platform-dev-airflow-worker-1", "bash", "-c", inner],
                capture_output=True,
                text=True,
                timeout=8,
            )
            if proc.stdout.strip():
                out["airflow_log_tail"] = proc.stdout.strip()
        except Exception:
            pass

print(json.dumps(out, ensure_ascii=False, default=str))
"""

    client = None
    try:
        client = _open_ssh(cfg, timeout=5)
        stdin, stdout, stderr = client.exec_command("python3 -", timeout=15)
        stdin.write(remote_py)
        stdin.channel.shutdown_write()
        raw_out = stdout.read().decode("utf-8", errors="ignore").strip()
        raw_err = stderr.read().decode("utf-8", errors="ignore").strip()
        client.close()
        if raw_out:
            data = json.loads(raw_out)
            data["available"] = True
            return data
        return {"available": False, "error": raw_err or "Sin salida de inspección remota."}
    except Exception as exc:
        if client:
            client.close()
        return {"available": False, "error": str(exc)}


def update_sqlite_columns_to_review(
    cfg: Dict[str, Any],
    remote_sqlite_paths: List[str],
    columns_to_review: List[str],
    anomaly_dirs: List[str],
    local_sqlite_paths: List[str] = None,
    drop_columns: List[str] = None,
) -> Dict[str, Any]:
    """Actualiza columns_to_review, alinea columnas obsoletas (B.5) en SQLites remotos/locales y limpia anomalías vía SSH."""
    results: Dict[str, Any] = {"remote_updated": [], "local_updated": [], "cleaned_dirs": [], "dropped_cols": [], "errors": []}
    cols_to_drop = [c.strip() for c in (drop_columns or []) if c and c.strip()]

    def _apply_local_sqlite(lp: str):
        conn = sqlite3.connect(lp)
        try:
            cur = conn.cursor()
            if cols_to_drop:
                tables = [r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
                data_tbl = "data_melted" if "data_melted" in tables else next((t for t in tables if t != "columns_to_review"), None)
                if data_tbl:
                    existing = [d[1] for d in cur.execute(f"PRAGMA table_info('{data_tbl}')").fetchall()]
                    for dc in cols_to_drop:
                        if dc in existing:
                            cur.execute(f'ALTER TABLE "{data_tbl}" DROP COLUMN "{dc}"')
                            results["dropped_cols"].append(f"{lp}:{dc}")
            if columns_to_review:
                conn.execute("DROP TABLE IF EXISTS columns_to_review")
                conn.execute("CREATE TABLE columns_to_review (column TEXT)")
                for col in columns_to_review:
                    conn.execute("INSERT INTO columns_to_review (column) VALUES (?)", (col,))
            conn.commit()
        finally:
            conn.close()

    # 1. Local SQLites
    for lp in (local_sqlite_paths or []):
        if os.path.isfile(lp):
            try:
                _apply_local_sqlite(lp)
                results["local_updated"].append(lp)
            except Exception as exc:
                results["errors"].append(f"Local {lp}: {exc}")

    # 2. Remote SQLites + Cleanup via SSH
    if remote_sqlite_paths or anomaly_dirs:
        remote_py = f"""
import os, shutil, json, sqlite3
paths = {json.dumps(remote_sqlite_paths)}
cols = {json.dumps(columns_to_review)}
drops = {json.dumps(cols_to_drop)}
anoms = {json.dumps(anomaly_dirs)}
res = {{"updated": [], "cleaned": [], "dropped": [], "errors": []}}

for p in paths:
    if not os.path.isfile(p):
        res["errors"].append(f"No existe: {{p}}")
        continue
    try:
        conn = sqlite3.connect(p)
        cur = conn.cursor()
        if drops:
            tables = [r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
            data_tbl = "data_melted" if "data_melted" in tables else next((t for t in tables if t != "columns_to_review"), None)
            if data_tbl:
                existing = [d[1] for d in cur.execute(f"PRAGMA table_info('{{data_tbl}}')").fetchall()]
                to_drop = [dc for dc in drops if dc in existing]
                if to_drop:
                    try:
                        for dc in to_drop:
                            cur.execute(f'ALTER TABLE "{{data_tbl}}" DROP COLUMN "{{dc}}"')
                            res["dropped"].append(f"{{p}}:{{dc}}")
                    except Exception:
                        keep = [c for c in existing if c not in to_drop]
                        keep_sql = ", ".join(f'"{{c}}"' for c in keep)
                        cur.execute(f'CREATE TABLE "{{data_tbl}}__new" AS SELECT {{keep_sql}} FROM "{{data_tbl}}"')
                        cur.execute(f'DROP TABLE "{{data_tbl}}"')
                        cur.execute(f'ALTER TABLE "{{data_tbl}}__new" RENAME TO "{{data_tbl}}"')
                        for dc in to_drop:
                            res["dropped"].append(f"{{p}}:{{dc}}")
        if cols:
            conn.execute("DROP TABLE IF EXISTS columns_to_review")
            conn.execute("CREATE TABLE columns_to_review (column TEXT)")
            for c in cols:
                conn.execute("INSERT INTO columns_to_review (column) VALUES (?)", (c,))
        conn.commit()
        conn.close()
        res["updated"].append(p)
    except Exception as e:
        res["errors"].append(f"{{p}}: {{e}}")

for d in anoms:
    if os.path.isdir(d) and "__" in os.path.basename(d.rstrip("/")):
        try:
            shutil.rmtree(d)
            res["cleaned"].append(d)
        except Exception as e:
            res["errors"].append(f"rm {{d}}: {{e}}")

print(json.dumps(res, ensure_ascii=False))
"""
        client = None
        try:
            client = _open_ssh(cfg, timeout=8)
            out, err = "", ""
            for runner in (
                "docker exec -i data-processing-platform-dev-airflow-worker-1 python3 -",
                "python3 -",
            ):
                stdin, stdout, stderr = client.exec_command(runner, timeout=20)
                stdin.write(remote_py)
                stdin.channel.shutdown_write()
                out = stdout.read().decode("utf-8", errors="ignore").strip()
                err = stderr.read().decode("utf-8", errors="ignore").strip()
                if out:
                    break
            client.close()
            if out:
                parsed = json.loads(out)
                results["remote_updated"] = parsed.get("updated", [])
                results["cleaned_dirs"] = parsed.get("cleaned", [])
                results["dropped_cols"].extend(parsed.get("dropped", []))
                results["errors"].extend(parsed.get("errors", []))
            elif err:
                results["errors"].append(err)
        except Exception as exc:
            if client:
                client.close()
            results["errors"].append(f"SSH: {exc}")

    return results


def verify_four_surfaces(
    cfg: Dict[str, Any],
    engine,
    data_engine,
    robot_code: str,
    country: str = "BO",
) -> Dict[str, Any]:
    """Audita las 4 superficies de cierre: platform_db.report, excepciones, DATA_DB_<PAIS> y anomalías remotas."""
    report_info = None
    exceptions_count = 0
    if engine and robot_code:
        try:
            with engine.connect() as conn:
                row = conn.execute(
                    text(
                        'SELECT id_report, code, converted_to, migrated_to, "isActive", file_extension '
                        "FROM report WHERE code = :code LIMIT 1"
                    ),
                    {"code": robot_code},
                ).mappings().first()
                if row:
                    report_info = {k: str(v) if v is not None else None for k, v in dict(row).items()}
                    ex = conn.execute(
                        text("SELECT COUNT(*) FROM conversion_exceptions WHERE id_report = :id_rep"),
                        {"id_rep": row["id_report"]},
                    ).scalar()
                    exceptions_count = int(ex or 0)
        except Exception as exc:
            report_info = {"error": str(exc)}

    data_db_info: Dict[str, Any] = {"checked": False}
    if data_engine and robot_code:
        try:
            with data_engine.connect() as conn:
                tbl = conn.execute(
                    text(
                        "SELECT table_schema, table_name FROM information_schema.tables "
                        "WHERE table_name = :tname LIMIT 1"
                    ),
                    {"tname": f"DATA_{robot_code}"},
                ).mappings().first()
                if tbl:
                    full_tbl = f'"{tbl["table_schema"]}"."{tbl["table_name"]}"'
                    stats = conn.execute(
                        text(
                            f"SELECT MAX(fecha) AS max_fecha, COUNT(*) AS total_rows, "
                            f"COUNT(*) FILTER (WHERE fecha = (SELECT MAX(fecha) FROM {full_tbl})) AS latest_rows "
                            f"FROM {full_tbl}"
                        )
                    ).mappings().first()
                    data_db_info = {
                        "checked": True,
                        "table": full_tbl,
                        "max_fecha": str(stats["max_fecha"]) if stats else None,
                        "latest_rows": int(stats["latest_rows"] or 0) if stats else 0,
                        "total_rows": int(stats["total_rows"] or 0) if stats else 0,
                    }
        except Exception as exc:
            data_db_info = {"checked": False, "error": str(exc)}

    audit = fetch_pipeline_audit(country)
    filtered_monitor = audit
    if audit.get("available") and isinstance(audit.get("data"), dict):
        robots_list = audit["data"].get("robots") or []
        matched = [
            rb for rb in robots_list
            if rb.get("code") == robot_code or (robot_code and str(rb.get("code", "")).startswith(robot_code))
        ]
        filtered_monitor = {
            "available": True,
            "matched_robot": matched[0] if matched else None,
            "all_matched": matched,
        }

    return {
        "platform_db": report_info,
        "conversion_exceptions_count": exceptions_count,
        "data_db": data_db_info,
        "pipeline_monitor": filtered_monitor,
    }


def fetch_pipeline_audit(country: str = "BO", audit_url: str = "http://10.0.0.16:8090/api/audit") -> Dict[str, Any]:
    """Consulta el endpoint de Pipeline Monitor si es alcanzable en la red/VPN."""
    try:
        resp = requests.get(f"{audit_url}?country={country.upper()}", timeout=3)
        if resp.status_code == 200:
            return {"available": True, "data": resp.json()}
        return {"available": False, "error": f"HTTP {resp.status_code}"}
    except Exception as exc:
        return {"available": False, "error": str(exc)}


def validate_two_methods_rule(code_str: str) -> Tuple[bool, str]:
    """Verifica la Regla Estricta de 2 Métodos para robots de conversión."""
    if not code_str.strip():
        return True, "Sin código que validar."
    try:
        tree = ast.parse(code_str)
    except SyntaxError as exc:
        return False, f"Error de sintaxis Python en línea {exc.lineno}: {exc.msg}"

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            methods = [n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            if "__init__" in methods:
                return False, f"La clase '{node.name}' define __init__, lo cual está prohibido."
            allowed = {"extraction", "validate_data_results"}
            extra = [m for m in methods if m not in allowed]
            if extra:
                return False, (
                    f"La clase '{node.name}' viola la Regla de 2 Métodos; "
                    f"métodos extra encontrados: {extra}. Deben ir anidados dentro de extraction()."
                )
    return True, "Regla de 2 Métodos validada correctamente."


def _extract_json_object(raw_text: str) -> Optional[Dict[str, Any]]:
    text_clean = raw_text.strip()
    if text_clean.startswith("```"):
        text_clean = re.sub(r"^```(?:json)?\s*", "", text_clean)
        text_clean = re.sub(r"\s*```$", "", text_clean)
    try:
        return json.loads(text_clean)
    except Exception:
        match = re.search(r"\{[\s\S]*\}", text_clean)
        if match:
            try:
                return json.loads(match.group(0))
            except Exception:
                return None
    return None


def analyze_incident_with_gemini(
    ticket: Dict[str, Any],
    db_context: Dict[str, Any],
    remote_evidence: Dict[str, Any] = None,
    robot_code_content: str = "",
    robot_file_path: str = "",
    extra_logs: str = "",
    api_key: str = DEFAULT_GEMINI_API_KEY,
) -> Dict[str, Any]:
    """Envía toda la evidencia del incidente (Taiga + DB + SSH SQLites + Código) a Gemini API."""
    clean_key = (api_key or "").strip()
    if not clean_key:
        return {
            "success": False,
            "error": "GEMINI_API_KEY no configurada. Configúrala en Ajustes (.env).",
        }

    comments_text = "\n".join(
        f"- [{c.get('created_at', '')[:16]}] {c.get('author', '')}: {c.get('comment', '')}"
        for c in (ticket.get("comments") or [])
    )

    code_snippet = robot_code_content or ""
    if len(code_snippet) > 14000:
        code_snippet = code_snippet[:14000] + "\n# ... [truncado por longitud]"

    user_prompt = f"""Analiza este incidente de DATAX Platform:

## 1. Ticket de Taiga (#{ticket.get('ref', '?')})
- **Asunto:** {ticket.get('subject', '')}
- **Estado actual:** {ticket.get('status', '')}
- **Descripción / Logs en Taiga:**
{ticket.get('description', '') or '(sin descripción)'}

- **Comentarios previos:**
{comments_text or '(sin comentarios)'}

## 2. Logs adicionales provistos por el revisor
{extra_logs or '(ninguno)'}

## 3. Evidencia de PostgreSQL (`platform_db`)
{json.dumps(db_context, ensure_ascii=False, indent=2)}

## 4. Evidencia Remota vía SSH (SQLites Referencia vs Anomalía, Carpetas __*, Log Airflow)
{json.dumps(remote_evidence or {"available": False}, ensure_ascii=False, indent=2)}

## 5. Código actual del robot ({robot_file_path or 'no encontrado en repo local'})
```python
{code_snippet or '# Código no disponible localmente'}
```
"""

    models = get_available_gemini_models(clean_key)
    last_error = "No se pudo obtener respuesta de Gemini."

    for ver, model_name in models[:6]:
        url = f"https://generativelanguage.googleapis.com/{ver}/models/{model_name}:generateContent"
        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": f"{PLAYBOOK_SYSTEM_PROMPT}\n\n{user_prompt}"}],
                }
            ],
            "generationConfig": {
                "temperature": 0.15,
                "maxOutputTokens": 4096,
            },
        }
        try:
            resp = requests.post(
                url,
                headers={"Content-Type": "application/json", "x-goog-api-key": clean_key},
                json=payload,
                timeout=60,
            )
            if resp.status_code == 404:
                RETIRED_GEMINI_MODELS.add(model_name)
                last_error = f"Modelo {model_name} no disponible (404)."
                continue
            if resp.status_code != 200:
                last_error = f"HTTP {resp.status_code} ({model_name}): {resp.text[:300]}"
                continue

            data = resp.json()
            usage = extract_usage_from_response(data, model=model_name)
            if usage:
                record_token_usage(
                    module="monitor",
                    action="monitor_analyze",
                    usage=usage,
                    report_code=ticket.get("robot_code") or f"TAIGA_{ticket.get('ref', '')}",
                )

            candidates = data.get("candidates") or []
            if not candidates:
                last_error = f"Respuesta sin candidatos de {model_name}."
                continue

            parts = candidates[0].get("content", {}).get("parts", [])
            raw_text = "".join(p.get("text", "") for p in parts)
            parsed = _extract_json_object(raw_text)
            if not parsed:
                last_error = f"Gemini ({model_name}) no devolvió JSON válido."
                continue

            code_patch = parsed.get("code_patch") or ""
            rule_ok, rule_msg = (True, "")
            if code_patch.strip() and parsed.get("robot_type") == "conversion":
                rule_ok, rule_msg = validate_two_methods_rule(code_patch)

            return {
                "success": True,
                "model_used": model_name,
                "analysis": parsed,
                "guardrail_check": {"passed": rule_ok, "message": rule_msg},
            }
        except Exception as exc:
            last_error = f"Excepción con {model_name}: {exc}"

    return {"success": False, "error": last_error}
