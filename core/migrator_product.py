"""Motor de creación, inspección y migración de Robots de Producto (Fase 4 - DB_...)."""

import os
import re
import sqlite3
from typing import Any, Dict, List, Optional, Tuple
import pandas as pd
from sqlalchemy import text


MANDATORY_PRODUCT_COLUMNS = [
    {"name": "id", "type": "UUID PRIMARY KEY DEFAULT gen_random_uuid()", "mandatory": True},
    {"name": "robot", "type": "character varying(255)", "mandatory": True},
    {"name": "fecha_creacion", "type": "date DEFAULT CURRENT_DATE", "mandatory": True},
    {"name": "fecha_modificacion", "type": "timestamp DEFAULT CURRENT_TIMESTAMP", "mandatory": True},
    {"name": "observations", "type": "text", "mandatory": True},
]

DAG_TEMPLATE_MAP = {
    "python": "dags.templates.product_template",
    "dbt": "dags.templates.product_dbt_template",
    "star": "dags.templates.product_star_model_template",
}


def extract_country_from_product_code(product_code: str) -> str:
    """Extrae el código de país (2 letras) desde DB_<PAIS>_<NUM>, por defecto 'BO'."""
    if not product_code:
        return "BO"
    match = re.match(r"^[A-Z]+_([A-Z]{2})_", product_code.strip().upper())
    return match.group(1) if match else "BO"


def sanitize_identifier(name: str) -> str:
    """Normaliza identificadores SQL a snake_case seguro."""
    cleaned = re.sub(r"[^a-zA-Z0-9_]", "_", str(name or "").strip().lower())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    return cleaned or "col"


def _detect_product_type(
    has_py_reports: bool,
    has_dbt_mart: bool,
    py_contents: List[str],
    dag_content: str,
) -> str:
    """Clasifica un producto en 'python', 'dbt' o 'star' según sus artefactos.

    La plantilla que importa el DAG es la fuente de verdad: los productos DBT de V1 conservan
    archivos .py antiguos y no por eso son modelo estrella.
    """
    if "product_star_model_template" in dag_content:
        return "star"
    if "product_dbt_template" in dag_content:
        return "dbt"
    if re.search(r"templates\.product_template\b", dag_content):
        return "python"
    combined_py = "\n".join(py_contents)
    if (has_py_reports and has_dbt_mart) or "add_dim_cols" in combined_py or re.search(r"\bdims\s*=", combined_py):
        return "star"
    if has_dbt_mart and not has_py_reports:
        return "dbt"
    return "python"


def _find_dag_file(repo_path: str, product_code: str) -> Optional[str]:
    """Busca un archivo DAG para product_code dentro de dags/<pais>/product/."""
    country = extract_country_from_product_code(product_code)
    dags_root = os.path.join(repo_path, "dags")
    # Nombre real de la carpeta (CL, bo...): en Windows "cl" y "CL" son la misma y se mostraría mal la ruta
    real_dirs = [d for d in os.listdir(dags_root) if d.lower() == country.lower()] if os.path.isdir(dags_root) else []
    candidates = [os.path.join(dags_root, d, "product", f"{product_code}.py") for d in real_dirs] + [
        os.path.join(dags_root, "product", f"{product_code}.py"),
    ]
    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    return None


def scan_products_in_repo(repo_path: str) -> List[Dict[str, Any]]:
    """Escanea models/product/, dbt/product/models/marts/ y dags/ en un repositorio."""
    if not repo_path or not os.path.isdir(repo_path):
        return []

    found_codes: Dict[str, Dict[str, Any]] = {}

    def ensure_entry(code: str) -> Dict[str, Any]:
        if code not in found_codes:
            found_codes[code] = {
                "code": code,
                "country": extract_country_from_product_code(code),
                "product_type": "python",
                "reports": [],
                "has_sql_skeleton": False,
                "has_dbt_mart": False,
                "has_dag": False,
                "files": [],
                "_py_contents": [],
                "_dag_content": "",
            }
        return found_codes[code]

    # 1. models/product/<CODE>/
    models_prod_dir = os.path.join(repo_path, "models", "product")
    if os.path.isdir(models_prod_dir):
        for entry in sorted(os.listdir(models_prod_dir)):
            entry_path = os.path.join(models_prod_dir, entry)
            if not os.path.isdir(entry_path):
                continue
            if not re.match(r"^DB_[A-Z]{2}_\d+", entry, re.IGNORECASE):
                continue

            item = ensure_entry(entry)
            for fname in sorted(os.listdir(entry_path)):
                fpath = os.path.join(entry_path, fname)
                if not os.path.isfile(fpath):
                    continue
                if fname in ("__init__.py", ".DS_Store") or fname.endswith(".pyc"):
                    continue

                item["files"].append(f"models/product/{entry}/{fname}")
                if fname.lower() == f"{entry.lower()}.sql":
                    item["has_sql_skeleton"] = True
                elif fname.endswith(".py"):
                    rep_code = os.path.splitext(fname)[0]
                    # <PRODUCTO>.py es la clase del propio producto, no un reporte
                    if rep_code.upper() != entry.upper() and rep_code not in item["reports"]:
                        item["reports"].append(rep_code)
                    try:
                        with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                            item["_py_contents"].append(f.read())
                    except Exception:
                        pass

    # 2. dbt/product/models/marts/<CODE>.sql
    dbt_marts_dir = os.path.join(repo_path, "dbt", "product", "models", "marts")
    if os.path.isdir(dbt_marts_dir):
        for fname in sorted(os.listdir(dbt_marts_dir)):
            if not fname.endswith(".sql"):
                continue
            code = os.path.splitext(fname)[0]
            if not re.match(r"^DB_[A-Z]{2}_\d+", code, re.IGNORECASE):
                continue
            item = ensure_entry(code)
            item["has_dbt_mart"] = True
            item["files"].append(f"dbt/product/models/marts/{fname}")
            # Extraer referencias a reportes D_XX_... desde el SQL DBT si no había archivos Python
            try:
                with open(os.path.join(dbt_marts_dir, fname), "r", encoding="utf-8", errors="ignore") as f:
                    sql_txt = f.read()
                for rep in sorted(set(re.findall(r"D_[A-Z]{2}_\d{9}_\d{2}", sql_txt))):
                    if rep not in item["reports"]:
                        item["reports"].append(rep)
            except Exception:
                pass

    # 3. DAG files & classification
    results: List[Dict[str, Any]] = []
    for code in sorted(found_codes.keys()):
        item = found_codes[code]
        dag_path = _find_dag_file(repo_path, code)
        if dag_path:
            item["has_dag"] = True
            rel_dag = os.path.relpath(dag_path, repo_path).replace("\\", "/")
            item["files"].append(rel_dag)
            try:
                with open(dag_path, "r", encoding="utf-8", errors="ignore") as f:
                    item["_dag_content"] = f.read()
            except Exception:
                pass

        has_py = len(item["_py_contents"]) > 0
        item["product_type"] = _detect_product_type(
            has_py_reports=has_py,
            has_dbt_mart=item["has_dbt_mart"],
            py_contents=item["_py_contents"],
            dag_content=item["_dag_content"],
        )
        item.pop("_py_contents", None)
        item.pop("_dag_content", None)
        results.append(item)

    return results


def load_product_files(repo_path: str, product_code: str) -> Dict[str, Any]:
    """Carga todos los archivos existentes de un producto en repo_path."""
    result: Dict[str, Any] = {
        "product_code": product_code,
        "country": extract_country_from_product_code(product_code),
        "product_type": "python",
        "sql_skeleton": "",
        "report_scripts": {},
        "dbt_mart_sql": "",
        "dag_py": "",
        "reports": [],
        "found": False,
    }
    if not repo_path or not os.path.isdir(repo_path):
        return result

    prod_dir = os.path.join(repo_path, "models", "product", product_code)
    py_contents: List[str] = []
    if os.path.isdir(prod_dir):
        for fname in sorted(os.listdir(prod_dir)):
            fpath = os.path.join(prod_dir, fname)
            if not os.path.isfile(fpath) or fname in ("__init__.py", ".DS_Store") or fname.endswith(".pyc"):
                continue
            try:
                with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
            except Exception:
                content = ""
            if fname.lower() == f"{product_code.lower()}.sql":
                result["sql_skeleton"] = content
                result["found"] = True
            elif fname.endswith(".py"):
                rep_code = os.path.splitext(fname)[0]
                result["report_scripts"][rep_code] = content
                py_contents.append(content)
                if rep_code.upper() != product_code.upper() and rep_code not in result["reports"]:
                    result["reports"].append(rep_code)
                result["found"] = True

    dbt_mart = os.path.join(repo_path, "dbt", "product", "models", "marts", f"{product_code}.sql")
    if os.path.isfile(dbt_mart):
        try:
            with open(dbt_mart, "r", encoding="utf-8", errors="ignore") as f:
                result["dbt_mart_sql"] = f.read()
            result["found"] = True
            for rep in sorted(set(re.findall(r"D_[A-Z]{2}_\d{9}_\d{2}", result["dbt_mart_sql"]))):
                if rep not in result["reports"]:
                    result["reports"].append(rep)
        except Exception:
            pass

    dag_path = _find_dag_file(repo_path, product_code)
    if dag_path:
        try:
            with open(dag_path, "r", encoding="utf-8", errors="ignore") as f:
                result["dag_py"] = f.read()
            result["found"] = True
        except Exception:
            pass

    result["product_type"] = _detect_product_type(
        has_py_reports=bool(py_contents),
        has_dbt_mart=bool(result["dbt_mart_sql"]),
        py_contents=py_contents,
        dag_content=result["dag_py"],
    )
    return result


def list_db_products(engine) -> Dict[str, Any]:
    """Inspecciona en modo lectura data_base y data_base_report en platform_db.

    Esquema real: data_base(db_code, name, data_frequency, csv_sql, ...) y
    data_base_report(db_code, report_code). Se detectan las columnas existentes para no
    fallar si alguna instalación tiene un esquema distinto.
    """
    if engine is None:
        return {"available": False, "columns": [], "products": [], "error": "Sin conexión a PostgreSQL"}

    try:
        with engine.connect() as conn:
            col_rows = conn.execute(
                text(
                    "SELECT table_schema, column_name, data_type "
                    "FROM information_schema.columns "
                    "WHERE table_name = 'data_base' "
                    "ORDER BY table_schema, ordinal_position;"
                )
            ).fetchall()

            if not col_rows:
                return {
                    "available": False,
                    "columns": [],
                    "products": [],
                    "error": "Tabla 'data_base' no encontrada en la BD actual",
                }

            schemas = [r[0] for r in col_rows]
            target_schema = "public" if "public" in schemas else schemas[0]
            db_columns = [{"name": r[1], "type": r[2]} for r in col_rows if r[0] == target_schema]
            col_names = [c["name"] for c in db_columns]
            code_col = "db_code" if "db_code" in col_names else ("code" if "code" in col_names else None)

            preferred = [
                "id_data_base", "db_code", "code", "name", "data_frequency", "update_frequenc",
                "data_since", "updated_to", "free_updated_to", "next_update_date", "source",
                "acronym", "source_language", "description", "csv_sql",
            ]
            selected_cols = [c for c in preferred if c in col_names] or col_names[:12]
            order_col = code_col or selected_cols[0]
            cols_sql = ", ".join(f'"{c}"' for c in selected_cols)
            rows = conn.execute(
                text(f'SELECT {cols_sql} FROM "{target_schema}"."data_base" ORDER BY "{order_col}" DESC LIMIT 300;')
            ).fetchall()

            products = []
            for r in rows:
                rec = {}
                for idx, c in enumerate(selected_cols):
                    val = r[idx]
                    rec[c] = str(val) if val is not None and not isinstance(val, (int, float, bool, str)) else val
                if code_col and code_col != "code":
                    rec["code"] = rec.get(code_col)
                rec["reports"] = []
                products.append(rec)

            dbr_cols = [
                r[0]
                for r in conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = :sch AND table_name = 'data_base_report';"
                    ),
                    {"sch": target_schema},
                ).fetchall()
            ]
            rel_map: Dict[Any, List[Dict[str, str]]] = {}
            key_field = None
            if "db_code" in dbr_cols and "report_code" in dbr_cols:
                key_field = "code"
                rel_rows = conn.execute(
                    text(
                        f'SELECT dbr.db_code, dbr.report_code, r.name '
                        f'FROM "{target_schema}"."data_base_report" dbr '
                        f'LEFT JOIN "{target_schema}"."report" r ON r.code = dbr.report_code '
                        f'ORDER BY dbr.db_code, dbr.report_code;'
                    )
                ).fetchall()
            elif "id_data_base" in dbr_cols and "id_report" in dbr_cols and "id_data_base" in selected_cols:
                key_field = "id_data_base"
                rel_rows = conn.execute(
                    text(
                        f'SELECT dbr.id_data_base, r.code, r.name '
                        f'FROM "{target_schema}"."data_base_report" dbr '
                        f'LEFT JOIN "{target_schema}"."report" r ON r.id_report = dbr.id_report;'
                    )
                ).fetchall()
            else:
                rel_rows = []
            for key, rep_code, rep_name in rel_rows:
                if rep_code:
                    rel_map.setdefault(key, []).append({"code": rep_code, "name": rep_name or ""})
            if key_field:
                for p in products:
                    p["reports"] = rel_map.get(p.get(key_field), [])

            return {
                "available": True,
                "schema": target_schema,
                "columns": db_columns,
                "products": products,
                "error": None,
            }
    except Exception as exc:
        return {"available": False, "columns": [], "products": [], "error": str(exc)}


def list_migrated_reports(engine=None, new_repo_path: str = "") -> List[Dict[str, Any]]:
    """Lista únicamente reportes ya migrados (migrated_to IS NOT NULL en platform_db.report), con respaldo local si no hay BD."""
    local_codes = set()
    if new_repo_path and os.path.isdir(os.path.join(new_repo_path, "models", "migration")):
        mig_root = os.path.join(new_repo_path, "models", "migration")
        for parent in sorted(os.listdir(mig_root)):
            parent_dir = os.path.join(mig_root, parent)
            if not os.path.isdir(parent_dir):
                continue
            for fname in sorted(os.listdir(parent_dir)):
                if fname.endswith(".py") and fname != "__init__.py":
                    code = os.path.splitext(fname)[0]
                    if re.match(r"^D_[A-Z]{2}_\d+", code):
                        local_codes.add(code)

    # 1. Consultar exclusivamente reportes con migrated_to IS NOT NULL en platform_db.report
    if engine is not None:
        try:
            with engine.connect() as conn:
                rows = conn.execute(
                    text(
                        "SELECT code, name, storage_table, migrated_to "
                        "FROM report "
                        "WHERE code IS NOT NULL AND migrated_to IS NOT NULL "
                        "ORDER BY migrated_to DESC, code ASC;"
                    )
                ).fetchall()
                return [
                    {
                        "code": code,
                        "name": name or "",
                        "storage_table": storage_table or code,
                        "migrated_to": str(migrated_to),
                        "has_local_migration": code in local_codes,
                        "source": "platform_db",
                    }
                    for code, name, storage_table, migrated_to in rows
                    if code
                ]
        except Exception:
            pass

    # 2. Respaldo local (solo si no hay conexión a PostgreSQL)
    return [
        {
            "code": code,
            "name": "",
            "storage_table": code,
            "migrated_to": None,
            "has_local_migration": True,
            "source": "repo_migration",
        }
        for code in sorted(local_codes)
    ]


def _parse_columns_from_sql_file(sql_path: str) -> List[Dict[str, str]]:
    """Extrae columnas de un archivo CREATE TABLE .sql de migración."""
    if not os.path.isfile(sql_path):
        return []
    try:
        with open(sql_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
        match = re.search(r"CREATE\s+TABLE[^(]*\((.*?)\)\s*(?:WITH|;|$)", content, re.IGNORECASE | re.DOTALL)
        if not match:
            return []
        body = match.group(1)
        cols = []
        for line in body.splitlines():
            line = line.strip().rstrip(",")
            if not line or line.startswith("--"):
                continue
            upper = line.upper()
            if upper.startswith(("PRIMARY ", "CONSTRAINT ", "FOREIGN ", "UNIQUE ")):
                continue
            m = re.match(r'^"?([a-zA-Z_][a-zA-Z0-9_]*)"?\s+([a-zA-Z0-9_ ]+)', line)
            if m:
                col_name = m.group(1)
                col_type = m.group(2).strip().split()[0].lower()
                cols.append({"name": col_name, "type": col_type})
        return cols
    except Exception:
        return []


def inspect_report_source_columns(
    report_code: str,
    engine=None,
    new_repo_path: str = "",
) -> Dict[str, Any]:
    """Obtiene columnas de la tabla origen de un reporte (BD -> migration .sql -> conversion .sqlite)."""
    report_code = (report_code or "").strip()
    if not report_code:
        return {"report_code": "", "source": "none", "columns": [], "table_name": ""}

    # 1. Intentar consultar tabla real en PostgreSQL
    if engine is not None:
        try:
            with engine.connect() as conn:
                storage_table = report_code
                storage_schema = None
                try:
                    row = conn.execute(
                        text("SELECT storage_table FROM report WHERE code = :c LIMIT 1;"),
                        {"c": report_code},
                    ).fetchone()
                    if row and row[0]:
                        raw_st = str(row[0]).strip()
                        if ";" in raw_st:
                            storage_schema, storage_table = [p.strip() for p in raw_st.split(";", 1)]
                        else:
                            storage_table = raw_st
                except Exception:
                    pass

                if storage_schema:
                    col_rows = conn.execute(
                        text(
                            "SELECT table_schema, column_name, data_type "
                            "FROM information_schema.columns "
                            "WHERE lower(table_schema) = lower(:sch) AND lower(table_name) = lower(:tbl) "
                            "ORDER BY ordinal_position;"
                        ),
                        {"sch": storage_schema, "tbl": storage_table},
                    ).fetchall()
                else:
                    col_rows = []

                if not col_rows:
                    col_rows = conn.execute(
                        text(
                            "SELECT table_schema, column_name, data_type "
                            "FROM information_schema.columns "
                            "WHERE lower(table_name) = lower(:tbl) "
                            "ORDER BY table_schema, ordinal_position;"
                        ),
                        {"tbl": storage_table},
                    ).fetchall()
                if col_rows:
                    sch = col_rows[0][0]
                    cols = [
                        {"name": r[1], "type": r[2]}
                        for r in col_rows
                        if r[0] == sch
                    ]
                    return {
                        "report_code": report_code,
                        "source": f"postgres ({sch}.{storage_table})",
                        "table_name": storage_table,
                        "columns": cols,
                    }
        except Exception:
            pass

    # 2. Fallback: archivo .sql en models/migration/<M_PARENT>/<report_code>.sql
    if new_repo_path:
        parent_base = report_code.rsplit("_", 1)[0] if "_" in report_code else report_code
        m_parent = re.sub(r"^D_", "M_", parent_base)
        sql_cand = os.path.join(new_repo_path, "models", "migration", m_parent, f"{report_code}.sql")
        cols = _parse_columns_from_sql_file(sql_cand)
        if cols:
            return {
                "report_code": report_code,
                "source": f"migration_sql ({m_parent}/{report_code}.sql)",
                "table_name": report_code,
                "columns": cols,
            }

        # 3. Fallback: archivo .sqlite en models/conversion/<C_PARENT>/<report_code>.sqlite
        c_parent = re.sub(r"^D_", "C_", parent_base)
        sqlite_cand = os.path.join(new_repo_path, "models", "conversion", c_parent, f"{report_code}.sqlite")
        if os.path.isfile(sqlite_cand):
            try:
                with sqlite3.connect(sqlite_cand) as sconn:
                    cur = sconn.cursor()
                    cur.execute("SELECT name FROM sqlite_master WHERE type='table';")
                    tables = [r[0] for r in cur.fetchall()]
                    tbl = "data_melted" if "data_melted" in tables else (tables[0] if tables else "")
                    if tbl:
                        cur.execute(f'PRAGMA table_info("{tbl}");')
                        cols = [
                            {"name": sanitize_identifier(r[1]), "type": (r[2] or "text").lower()}
                            for r in cur.fetchall()
                            if str(r[1]).lower() != "file"
                        ]
                        if cols:
                            return {
                                "report_code": report_code,
                                "source": f"conversion_sqlite ({c_parent}/{report_code}.sqlite)",
                                "table_name": report_code,
                                "columns": cols,
                            }
            except Exception:
                pass

    # 4. Fallback por defecto estándar de tabla migrada DATAX
    default_cols = [
        {"name": "titulo1", "type": "text"},
        {"name": "titulo2", "type": "text"},
        {"name": "nv1", "type": "text"},
        {"name": "nv2", "type": "text"},
        {"name": "nv3", "type": "text"},
        {"name": "fecha", "type": "date"},
        {"name": "valor", "type": "numeric"},
    ]
    return {
        "report_code": report_code,
        "source": "default_template",
        "table_name": report_code,
        "columns": default_cols,
    }


ENTITY_SUFFIX_RE = re.compile(
    r"\b(s\.?\s?a\.?|ltda\.?|s\.?\s?r\.?\s?l\.?|s\.?\s?a\.?\s?m\.?|ifd|ied|mutual|cooperativa|banco|bco\.?)(\s|$)",
    re.IGNORECASE,
)


PROFILE_SAMPLE_ROWS = 2000
TOTAL_ROW_RE = re.compile(r"^\s*total\b", re.IGNORECASE)
REFERENCE_RATE_RE = re.compile(r"\btasas?\b.*\bm[áa]xim[ao]s?\b", re.IGNORECASE)
MERGE_EXCLUDED = {"id", "robot", "fecha_creacion", "fecha_modificacion", "observations"}
NUMERIC_TYPES = ("numeric", "float", "double", "int", "decimal", "real", "bigint", "smallint")
SAFE_RULE_BUILTINS = {
    "str": str, "int": int, "float": float, "bool": bool, "len": len, "abs": abs,
    "round": round, "min": min, "max": max, "list": list, "set": set,
}


def _is_numeric_type(ctype: str) -> bool:
    return any(t in (ctype or "").lower() for t in NUMERIC_TYPES)


def json_safe_records(df: pd.DataFrame) -> List[Dict[str, Any]]:
    """Filas del dataframe listas para JSON (NaN/NA -> None, fechas y decimales -> texto)."""
    out = []
    for rec in df.to_dict(orient="records"):
        clean = {}
        for k, v in rec.items():
            if v is None or (not isinstance(v, (list, dict, str)) and pd.isna(v)):
                clean[k] = None
            elif isinstance(v, (int, float, bool, str)):
                clean[k] = v
            elif hasattr(v, "item"):
                clean[k] = v.item()
            else:
                clean[k] = str(v)
        out.append(clean)
    return out


def apply_product_rules(
    df_sample: pd.DataFrame,
    select_mapping: Dict[str, str],
    clean_rules: Optional[List[str]] = None,
    filter_rules: Optional[List[str]] = None,
):
    """Simula localmente get_load (select con alias) + las reglas de transform_report.

    Solo trabaja sobre la copia en memoria de la muestra; no escribe en ninguna BD.
    Devuelve (dataframe, error_o_None).
    """
    rename = {src: dst for src, dst in (select_mapping or {}).items() if src in df_sample.columns and dst}
    df = df_sample[list(rename)].rename(columns=rename).copy() if rename else df_sample.copy()
    error = None
    for rule in list(clean_rules or []) + list(filter_rules or []):
        scope = {"dataframe": df, "pd": pd, "re": re}
        try:
            exec(rule, {"__builtins__": SAFE_RULE_BUILTINS}, scope)
            df = scope["dataframe"]
        except Exception as exc:  # una regla rota no debe tumbar el perfilado
            error = f"{rule[:80]}...: {exc}"
    return df, error


def check_merge_keys(df: pd.DataFrame, business_columns: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Detecta claves repetidas antes de la carga.

    Product_Base.load_to_database hace un MERGE que empareja por todas las columnas no
    numéricas (menos id/robot/fechas de auditoría). Si dos filas de la misma carga comparten
    esa clave, PostgreSQL rechaza el MERGE ("MERGE command cannot affect row a second time").
    """
    key_cols = [
        sanitize_identifier(b.get("name", "")) for b in business_columns or []
        if b.get("name") and sanitize_identifier(b["name"]) not in MERGE_EXCLUDED and not _is_numeric_type(b.get("type", ""))
    ]
    key_cols = [c for c in key_cols if c in getattr(df, "columns", [])]
    if df is None or df.empty or not key_cols:
        return {"checked": False, "key_columns": key_cols, "rows": 0, "duplicate_groups": 0, "examples": [],
                "message": "Sin muestra suficiente para validar claves del MERGE."}
    counts = df.groupby(key_cols, dropna=False).size().reset_index(name="repeticiones")
    dups = counts[counts["repeticiones"] > 1].sort_values("repeticiones", ascending=False)
    ok = dups.empty
    return {
        "checked": True,
        "ok": ok,
        "key_columns": key_cols,
        "rows": int(len(df)),
        "duplicate_groups": int(len(dups)),
        "examples": json_safe_records(dups.head(5)),
        "message": (
            f"Clave única en {len(df)} filas de muestra." if ok else
            f"{len(dups)} combinaciones de ({', '.join(key_cols)}) se repiten: el MERGE de Product_Base fallará. "
            "Agrega una columna que las distinga (ej. un nivel nv omitido) o filtra las filas sobrantes."
        ),
    }


def _suggest_key_columns(df_sample: pd.DataFrame, select_mapping: Dict[str, str]) -> List[str]:
    """Columnas crudas no mapeadas (ej. titulo2) que harían única la clave del MERGE."""
    if df_sample is None or df_sample.empty:
        return []
    numeric_dst = {"valor"}
    key_src = [s for s, d in (select_mapping or {}).items() if s in df_sample.columns and s not in numeric_dst]
    if not key_src:
        return []
    suggestions = []
    for col in df_sample.columns:
        if col in select_mapping or col in numeric_dst or df_sample[col].nunique(dropna=True) <= 1:
            continue
        if not df_sample.duplicated(subset=key_src + [col], keep=False).any():
            suggestions.append(col)
    return suggestions[:5]


def _migration_paths(report_code: str, repo_paths: List[str]) -> Tuple[Optional[str], Optional[str]]:
    """(robot .py, tabla .sql) de migración de un reporte, buscando primero en V2."""
    base = report_code.rsplit("_", 1)[0] if "_" in report_code else report_code
    m_parent = re.sub(r"^D_", "M_", base)
    for repo in repo_paths:
        if not repo:
            continue
        folder = os.path.join(repo, "models", "migration", m_parent)
        py = os.path.join(folder, f"{report_code}.py")
        sql = os.path.join(folder, f"{report_code}.sql")
        if os.path.isfile(py) or os.path.isfile(sql):
            return (py if os.path.isfile(py) else None, sql if os.path.isfile(sql) else None)
    return None, None


def migration_table_columns(report_code: str, repo_paths: List[str]) -> List[str]:
    """Columnas de la tabla de migración según su CREATE TABLE (models/migration/M_.../<code>.sql)."""
    _py, sql = _migration_paths(report_code, repo_paths)
    if not sql:
        return []
    return [c["name"] for c in _parse_columns_from_sql_file(sql)]


def _decimal_of(series: pd.Series) -> str:
    vals = series.dropna().astype(str).head(200)
    commas = vals.str.contains(r"\d,\d{1,2}$").sum()
    dots = vals.str.contains(r"\d\.\d{1,2}$").sum()
    return "," if commas > dots else "."


def emulate_migration(report_code: str, df: pd.DataFrame, new_repo_path: str = "", old_repo_path: str = ""):
    """Reproduce en memoria lo que hace el DAG de migración con la salida de conversión:
    standard_report -> process_numeric_column (valor * factor) -> filter_table_columns.

    Ejecuta el robot de migración del propio repositorio (solo transforma un DataFrame; no
    toca ninguna BD). Devuelve (dataframe, nota) o (None, motivo) si no se pudo.
    """
    import importlib.util
    import sys as _sys

    repos = [p for p in (new_repo_path, old_repo_path) if p]
    py, _sql = _migration_paths(report_code, repos)
    table_cols = migration_table_columns(report_code, repos)
    out = df.copy()
    factor = 1
    steps = []
    if py:
        repo_root = os.path.abspath(os.path.join(os.path.dirname(py), "..", "..", ".."))
        if repo_root not in _sys.path:
            _sys.path.append(repo_root)  # al final: no tapa los módulos de la herramienta
        mod_name = f"_datax_migration_{report_code}"
        try:
            spec = importlib.util.spec_from_file_location(mod_name, py)
            mod = importlib.util.module_from_spec(spec)
            _sys.modules[mod_name] = mod  # Migration_Base usa inspect.getfile(self.__class__)
            spec.loader.exec_module(mod)
            robot_cls = getattr(mod, "Robot", None) or getattr(mod, report_code)
            meta, out = robot_cls().standard_report(out, 1)
            factor = (meta or {}).get("conversion_factor", 1) or 1
            steps.append("standard_report")
        except Exception as exc:
            return None, f"migración no emulada ({type(exc).__name__}: {str(exc)[:120]})"
    elif not table_cols:
        return None, "sin robot de migración"

    value_col = out.columns[-1] if "valor" not in out.columns else "valor"
    try:
        from models.conversion.tools.conversion_tools import to_numeric_datax  # mismo parser que Migration_Base
        out[value_col] = to_numeric_datax(serie=out[value_col], decimal_separator=_decimal_of(out[value_col]))
    except Exception:
        dec = _decimal_of(out[value_col])
        raw = out[value_col].astype(str).str.strip()
        if dec == ",":
            raw = raw.str.replace(".", "", regex=False).str.replace(",", ".", regex=False)
        out[value_col] = pd.to_numeric(raw, errors="coerce")
    out = out.dropna(subset=[value_col])
    if factor not in (1, 1.0):
        out[value_col] = out[value_col] * factor
        steps.append(f"valor x {factor:g}")
    if table_cols:
        out = out[[c for c in out.columns if str(c) in table_cols]]
        steps.append("columnas de la tabla .sql")
    m_parent = os.path.basename(os.path.dirname(py or _sql))
    return out, f"migración emulada ({m_parent}: {', '.join(steps)})"


def load_report_sample(
    report_code: str,
    engine=None,
    data_engine=None,
    new_repo_path: str = "",
    old_repo_path: str = "",
    max_rows: Optional[int] = PROFILE_SAMPLE_ROWS,
    date_range: Optional[Tuple[str, str]] = None,
):
    """Muestra de datos de un reporte: DATA_DB_<PAIS> -> SQLite de conversión -> columnas vacías.

    max_rows=None lee la tabla completa (comparación con Analyze: hay que comparar todas las filas).
    date_range=('AAAA-MM-DD', 'AAAA-MM-DD'): solo las filas de ese rango de 'fecha' (se filtra en la base; si la
    tabla no tiene esa columna, se filtra después en memoria). Sirve para comparar contra una muestra.
    Solo lectura. Devuelve (dataframe, nombre_de_la_fuente).
    """
    lim = f" LIMIT {int(max_rows)}" if max_rows else ""
    report_code = (report_code or "").strip()
    df_sample: Optional[pd.DataFrame] = None
    data_source_name = "none"

    # 1. Intentar cargar muestra real desde PostgreSQL (DATA_DB_<PAIS> o platform_db)
    storage_table = report_code
    storage_schema = None
    if engine is not None:
        try:
            with engine.connect() as conn:
                row = conn.execute(
                    text("SELECT storage_table FROM report WHERE code = :c LIMIT 1;"),
                    {"c": report_code},
                ).fetchone()
                if row and row[0]:
                    raw_st = str(row[0]).strip()
                    if ";" in raw_st:
                        storage_schema, storage_table = [p.strip() for p in raw_st.split(";", 1)]
                    else:
                        storage_table = raw_st
        except Exception:
            pass

    # Conectar a DATA_DB_<PAIS> si data_engine está disponible
    active_engine = data_engine or engine
    if active_engine is not None and storage_table:
        try:
            with active_engine.connect() as conn:
                tbl_query = f'"{storage_schema}"."{storage_table}"' if storage_schema else f'"{storage_table}"'
                df_sample = None
                if date_range:
                    try:
                        df_sample = pd.read_sql_query(
                            text(f"SELECT * FROM {tbl_query} WHERE left(fecha::text, 10) BETWEEN :a AND :b{lim};"),
                            con=conn, params={"a": date_range[0], "b": date_range[1]})
                        data_source_name = (f"postgresql ({storage_schema or 'public'}.{storage_table}, "
                                            f"{date_range[0]} a {date_range[1]})")
                    except Exception:  # sin columna 'fecha': se lee entera y se filtra en memoria
                        df_sample = None
                        conn.rollback()
                if df_sample is None:
                    df_sample = pd.read_sql_query(text(f"SELECT * FROM {tbl_query}{lim};"), con=conn)
                    data_source_name = f"postgresql ({storage_schema or 'public'}.{storage_table})"
        except Exception:
            df_sample = None

    # 2. Respaldo local: SQLite de conversión en output/ o models/conversion/
    if df_sample is None or df_sample.empty:
        parent_base = report_code.rsplit("_", 1)[0] if "_" in report_code else report_code
        c_parent = re.sub(r"^D_", "C_", parent_base)
        candidate_paths = [
            os.path.join(new_repo_path, "output", f"{report_code}.sqlite") if new_repo_path else "",
            os.path.join(new_repo_path, "models", "conversion", c_parent, f"{report_code}.sqlite") if new_repo_path else "",
            os.path.join(old_repo_path, "models", "conversion", c_parent, f"{report_code}.sqlite") if old_repo_path else "",
            os.path.join("output", f"{report_code}.sqlite"),
        ]
        for cpath in candidate_paths:
            if cpath and os.path.isfile(cpath):
                try:
                    with sqlite3.connect(cpath) as sconn:
                        tables = [r[0] for r in sconn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()]
                        data_tables = [t for t in tables if t != "columns_to_review"]
                        tbl = next((t for t in (report_code, "data_melted") if t in data_tables), data_tables[0] if data_tables else "")
                        if tbl:
                            df_sample = pd.read_sql_query(f'SELECT * FROM "{tbl}"{lim};', con=sconn)
                            data_source_name = f"sqlite ({os.path.basename(cpath)})"
                            break
                except Exception:
                    pass
        # El producto lee la tabla de MIGRACIÓN, no la de conversión: sin BD se reproduce
        # el robot de migración sobre la muestra para tener sus mismas columnas.
        if df_sample is not None and not df_sample.empty and data_source_name.startswith("sqlite"):
            migrated, note = emulate_migration(report_code, df_sample, new_repo_path, old_repo_path)
            if migrated is not None:
                df_sample = migrated
                data_source_name = f"{data_source_name} + {note}"

    # Rango de fechas que no se pudo filtrar en la base (SQLite local o columna con otro nombre)
    if date_range and df_sample is not None and not df_sample.empty and f"{date_range[0]} a {date_range[1]}" not in data_source_name:
        dcol = next((c for c in df_sample.columns if str(c).lower() in ("fecha", "tiempo")), None)
        if dcol is not None:
            t = pd.to_datetime(df_sample[dcol], errors="coerce")
            df_sample = df_sample[(t >= pd.Timestamp(date_range[0])) & (t < pd.Timestamp(date_range[1]) + pd.Timedelta(days=1))]
            data_source_name += f" (filtrado {date_range[0]} a {date_range[1]})"

    # 3. Si no hay datos, construir un dataframe representativo con inspect_report_source_columns
    if df_sample is None or df_sample.empty:
        col_info = inspect_report_source_columns(report_code, engine, new_repo_path)
        col_names = [c["name"] for c in col_info.get("columns", [])]
        data_source_name = col_info.get("source", "plantilla")
        df_sample = pd.DataFrame(columns=col_names or ["titulo1", "nv1", "nv2", "fecha", "valor"])
    return df_sample, data_source_name


def detect_frequency(dates: pd.Series) -> str:
    """Frecuencia según la separación habitual entre fechas distintas ('' si no hay datos suficientes)."""
    d = pd.to_datetime(dates, errors="coerce").dropna().drop_duplicates().sort_values()
    if len(d) < 3:
        return ""
    gap = d.diff().dropna().dt.days.median()
    for limit, name in ((4, "diario"), (10, "semanal"), (45, "mensual"), (120, "trimestral"), (240, "semestral")):
        if gap <= limit:
            return name
    return "anual"


def profile_report_data(
    report_code: str,
    engine=None,
    data_engine=None,
    new_repo_path: str = "",
    old_repo_path: str = "",
) -> Dict[str, Any]:
    """Motor heurístico de inferencia y perfilado automático para crear productos sin requerir DB histórica ni Analyze."""
    report_code = (report_code or "").strip()
    country = extract_country_from_product_code(report_code)
    df_sample, data_source_name = load_report_sample(
        report_code, engine, data_engine, new_repo_path, old_repo_path
    )

    # 4. Inferencia Semántica y Clasificación Heurística
    select_mappings: Dict[str, str] = {}
    business_columns: List[Dict[str, Any]] = []
    filter_rules: List[str] = []
    clean_rules: List[str] = []
    scale_factor = 1.0
    detected_scale = "Unidades"
    detected_totals: Dict[str, List[str]] = {}
    group_labels: Dict[str, List[str]] = {}

    # Escaneo de títulos para escala y metadatos
    for col in df_sample.columns:
        col_lower = col.lower()
        if col_lower.startswith("titulo"):
            vals = df_sample[col].dropna().astype(str).unique()
            vals_str = " ".join(vals).lower()
            if "miles de" in vals_str or "en miles" in vals_str:
                scale_factor = 1000.0
                detected_scale = "Miles (* 1000)"
            elif "millones de" in vals_str or "en millones" in vals_str:
                scale_factor = 1000000.0
                detected_scale = "Millones (* 1000000)"
            elif "porcentajes" in vals_str or "en porcentajes" in vals_str or "%" in vals_str:
                detected_scale = "Porcentaje (%)"

    # Escaneo de dimensiones jerárquicas nv1..nvN
    nv_cols = [c for c in df_sample.columns if re.match(r"^nv\d+$", c.lower()) or c.lower() in ("detalle", "concepto", "subcuenta")]
    
    for idx, col in enumerate(nv_cols):
        vals = [str(v).strip() for v in df_sample[col].dropna().unique() if str(v).strip()]
        vals_lower = [v.lower() for v in vals]
        vals_set = set(vals_lower)
        cardinality = len(vals)

        has_bracket_codes = any(re.match(r"^\[\d+\]", v) for v in vals)

        inferred_name = f"nivel_{idx+1}"
        col_type = "text"

        if any(ft in vals_str for vals_str in vals_lower for ft in ["banco", "cooperativa", "entidad", "financiera"]) and cardinality <= 15:
            inferred_name = "tipo_entidad"
        elif sum(1 for v in vals_lower if ENTITY_SUFFIX_RE.search(v)) >= max(1, len(vals_lower) // 3):
            # Razones sociales (S.A., Ltda., S.R.L., IFD...) en vez de una lista fija de nombres
            inferred_name = "entidad"
        elif has_bracket_codes or any(w in vals_str for vals_str in vals_lower for w in ["activo", "pasivo", "patrimonio", "disponible", "cartera", "exigible", "produccion", "siniestro"]):
            inferred_name = "cuenta" if not any(b["name"] == "cuenta" for b in business_columns) else "subcuenta"
        elif any(s in vals_lower for s in ["productivo", "comercio y servicios", "comercio", "servicios"]):
            inferred_name = "clasificacion"
        elif any(s in vals_lower for s in ["micro empresa", "pequeña empresa", "mediana empresa", "gran empresa"]):
            inferred_name = "tipo_empresa"
        elif any(m in vals_set for m in ["mn", "me", "ufv", "usd", "bs"]):
            inferred_name = "moneda"
        else:
            inferred_name = f"categoria_{idx+1}"

        # Evitar colisión de nombres
        existing_names = [b["name"] for b in business_columns]
        if inferred_name in existing_names:
            inferred_name = f"{inferred_name}_{idx+1}"

        select_mappings[col] = inferred_name
        business_columns.append({"name": inferred_name, "type": col_type, "sample": vals[:3]})

        if has_bracket_codes:
            oname = f"orden_{inferred_name}"
            business_columns.append({
                "name": oname, "type": "integer",
                "sample": [m.group(1) for m in (re.match(r"^\[(\d+)\]", v) for v in vals) if m][:3],
            })
            clean_rules.append(
                f"dataframe['{oname}'] = pd.to_numeric(dataframe['{inferred_name}'].astype(str)"
                rf".str.extract(r'^\[(\d+)\]')[0], errors='coerce').astype('Int64')"
            )
            clean_rules.append(
                f"dataframe['{inferred_name}'] = dataframe['{inferred_name}'].astype(str)"
                rf".str.replace(r'^\[\d+\]\s*', '', regex=True)"
            )

        # Detección de filas de totales o banners espurios
        for v in vals:
            # Solo tasas de referencia ("Tasa Máxima ..."): "Temperatura Máxima" es un dato real, no un aviso
            if v.endswith("*") or REFERENCE_RATE_RE.search(v) or "banner" in v.lower():
                filter_rules.append(f"dataframe = dataframe[dataframe['{inferred_name}'] != {v!r}]")
        total_vals = [v for v in vals if TOTAL_ROW_RE.search(v)]
        col_values = df_sample[col].dropna().astype(str).str.strip()
        total_share = float(col_values.str.contains(TOTAL_ROW_RE).mean()) if len(col_values) else 0.0
        if total_vals and total_share >= 0.5:
            # "TOTAL HIDRO" en todas las filas es una etiqueta de grupo, no una fila de total: no se filtra
            group_labels[inferred_name] = total_vals[:8]
            total_vals = []
        if total_vals:
            detected_totals[inferred_name] = total_vals[:8]
            # Las filas "Total ..." son sumas del propio reporte: duplican el hecho y rompen el MERGE
            filter_rules.append(
                f"dataframe = dataframe[~dataframe['{inferred_name}'].astype(str)"
                rf".str.contains(r'^\s*total\b', case=False, na=False)]"
            )

    # Mapeo de fecha
    if "fecha" in df_sample.columns:
        select_mappings["fecha"] = "tiempo"
        business_columns.append({"name": "tiempo", "type": "date", "sample": [str(v) for v in df_sample["fecha"].dropna().unique()[:3]]})

    # Mapeo de hecho numérico (valor)
    if "valor" in df_sample.columns:
        fact_name = "tasa" if "Porcentaje" in detected_scale else ("monto_bs" if scale_factor == 1000.0 else "monto")
        select_mappings["valor"] = fact_name
        business_columns.append({"name": fact_name, "type": "numeric", "sample": [str(v) for v in df_sample["valor"].dropna().unique()[:3]]})

    # Generar preview de datos transformados (select + reglas de limpieza/filtro, como transform_report)
    preview_rows = []
    rules_error = None
    df_transformed = pd.DataFrame()
    if not df_sample.empty:
        df_transformed, rules_error = apply_product_rules(df_sample, select_mappings, clean_rules, filter_rules)
        selected_preview_cols = [b["name"] for b in business_columns if b["name"] in df_transformed.columns]
        preview_rows = json_safe_records(df_transformed[selected_preview_cols].head(8))
    duplicate_check = check_merge_keys(df_transformed, business_columns)
    if duplicate_check.get("checked") and not duplicate_check.get("ok"):
        duplicate_check["suggested_columns"] = _suggest_key_columns(df_sample, select_mappings)

    # Mapeo en formato de pares para el frontend: [{src, dst}]
    pairs = [{"src": src, "dst": dst} for src, dst in select_mappings.items()]

    return {
        "success": True,
        "report_code": report_code,
        "source": data_source_name,
        "country": country,
        "detected_scale": detected_scale,
        "detected_frequency": detect_frequency(df_sample["fecha"]) if "fecha" in df_sample.columns else "",
        "scale_factor": scale_factor,
        "select_mappings": select_mappings,
        "pairs": pairs,
        "business_columns": business_columns,
        "filter_rules": filter_rules,
        "clean_rules": clean_rules,
        "preview_rows": preview_rows,
        "raw_columns": list(df_sample.columns),
        "sample_rows": int(len(df_sample)),
        "rules_error": rules_error,
        "duplicate_check": duplicate_check,
        "detected_totals": detected_totals,
        "total_group_labels": group_labels,
    }


def list_dimension_tables(engine=None) -> List[Dict[str, Any]]:
    """Lista tablas dimensionales (dim_*) disponibles en PostgreSQL para Modelo Estrella."""
    defaults = [
        {"table_name": "dim_tiempo", "schema": "public", "columns": ["id_tiempo", "fecha", "anio", "mes"]},
    ]
    if engine is None:
        return defaults

    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT table_schema, table_name, column_name "
                    "FROM information_schema.columns "
                    "WHERE lower(table_name) LIKE 'dim\\_%' ESCAPE '\\' "
                    "ORDER BY table_schema, table_name, ordinal_position;"
                )
            ).fetchall()
            if not rows:
                return defaults
            grouped: Dict[Tuple[str, str], List[str]] = {}
            for sch, tbl, col in rows:
                grouped.setdefault((sch, tbl), []).append(col)
            return [
                {"table_name": tbl, "schema": sch, "columns": cols}
                for (sch, tbl), cols in grouped.items()
            ]
    except Exception:
        return defaults


# =============================================================================
# GENERADORES DE ARTEFACTOS (Python, DBT, Estrella y DAG)
# =============================================================================

def generate_product_sql(product_code: str, business_columns: List[Dict[str, str]]) -> str:
    """Genera el archivo SQL esqueleto para Producto Python con las 5 columnas obligatorias y trigger."""
    reserved = {"id", "robot", "fecha_creacion", "fecha_modificacion", "observations"}
    col_lines = [
        "    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),",
        "    robot character varying(255),",
    ]
    for col in business_columns or []:
        cname = sanitize_identifier(col.get("name", ""))
        # Sin "%": la precarga formatea el archivo con el operador % de Python
        ctype = (col.get("type") or "text").strip().replace("%", "")
        if not cname or cname in reserved:
            continue
        col_lines.append(f"    {cname} {ctype},")

    col_lines.extend([
        "    fecha_creacion date DEFAULT CURRENT_DATE,",
        "    fecha_modificacion timestamp DEFAULT CURRENT_TIMESTAMP,",
        "    observations text",
    ])
    body = "\n".join(col_lines)

    return f"""-- Product table skeleton for {product_code}
CREATE TABLE IF NOT EXISTS database."%s"
(
{body}
)
WITH (
    OIDS=FALSE
);

-- Trigger to update fecha_modificacion on row update
CREATE OR REPLACE FUNCTION actualizar_fecha_modificacion()
RETURNS TRIGGER AS $$
BEGIN
    NEW.fecha_modificacion = CURRENT_TIMESTAMP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- Nota: la precarga de Airflow reemplaza los marcadores de tabla con el codigo del producto;
-- debe haber exactamente 2 (CREATE TABLE y CREATE TRIGGER) y ningun otro signo de porcentaje.
CREATE TRIGGER trigger_actualizar_fecha_modificacion
BEFORE UPDATE ON database."%s"
FOR EACH ROW
EXECUTE FUNCTION actualizar_fecha_modificacion();
"""


CURRENCY_SUFFIX = {"BOB": "bs", "USD": "us", "EUR": "eur", "UFV": "ufv"}


def currency_column_names(mapping: Dict[str, str], currency_to: str = "BOB") -> Dict[str, str]:
    """Nombres de las columnas de fecha, monto y monto convertido según el mapeo `select`."""
    dsts = [sanitize_identifier(d) for d in (mapping or {}).values() if d]
    date_col = "tiempo" if "tiempo" in dsts else sanitize_identifier((mapping or {}).get("fecha", "tiempo"))
    amount_col = sanitize_identifier((mapping or {}).get("valor", "")) if (mapping or {}).get("valor") else ""
    if not amount_col:
        amount_col = next((d for d in dsts if d.startswith(FACT_NAME_HINTS)), "valor")
    suffix = CURRENCY_SUFFIX.get((currency_to or "").upper(), (currency_to or "conv").lower())
    base = re.sub(r"_(us|usd|bs|bob|eur|ufv|mn|me)$", "", amount_col)
    converted_col = f"{base}_{suffix}"
    if converted_col == amount_col:
        converted_col = f"{amount_col}_conv"
    return {"date_col": date_col, "amount_col": amount_col, "converted_col": converted_col}


def _period_end_py(date_col: str, frequency: str) -> str:
    """Analyze convierte con el TC del ÚLTIMO día del periodo (mensual: fin de mes), no con la fecha de la fila."""
    off = {"mensual": "MonthEnd", "trimestral": "QuarterEnd", "anual": "YearEnd"}.get((frequency or "").lower().strip())
    if not off:
        return f"row['{date_col}']"
    return f"(pd.to_datetime(row['{date_col}']) + pd.offsets.{off}(0)).strftime('%Y-%m-%d')"


# Código que se incrusta en el robot cuando el producto usa una tabla auxiliar (esquema data_aux_prod de
# DATA_DB_<PAÍS>). Es autocontenido: se conecta con las mismas variables DATA_DB_* que usa CurrencyExchange.
AUX_ENRICH_CODE = r'''

AUX_SCHEMA = "data_aux_prod"


def _aux_norm(value) -> str:
    text_value = "".join(ch for ch in unicodedata.normalize("NFKD", str(value)) if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", text_value).strip().lower()


def enrich_from_aux(dataframe: pd.DataFrame, table: str, df_key: str, aux_key: str, columns: dict,
                    aliases: dict = None, use_aux_name: bool = True, empty_value: str = None,
                    empty_values: dict = None) -> pd.DataFrame:
    """Agrega columnas de data_aux_prod.<table> cruzando df_key con aux_key: equivalencia manual,
    nombre exacto o nombre normalizado (sin mayúsculas, acentos ni espacios de más)."""
    host = os.environ.get("DATA_DB_HOST", "postgres")
    port = os.environ.get("DATA_DB_PORT", "5432")
    user = os.environ.get("DATA_DB_USER", "postgres")
    password = os.environ["DATA_DB_PASSWORD"]
    country = os.environ.get("COUNTRY", "BO")
    engine = create_engine(f"postgresql+psycopg2://{user}:{password}@{host}:{port}/DATA_DB_{country}")
    cols_sql = ", ".join('"' + c.replace('"', '""') + '"' for c in [aux_key] + list(columns))
    aux = pd.read_sql_query(f'SELECT {cols_sql} FROM "{AUX_SCHEMA}"."{table}"', con=engine)
    aux = aux.astype(object).where(aux.notna(), None)  # vacíos como None, no como el texto "None"
    aux = aux[aux[aux_key].notna()]
    aux[aux_key] = aux[aux_key].astype(str).str.strip()
    aux = aux[aux[aux_key] != ""]
    exact = {key: i for i, key in zip(aux.index, aux[aux_key])}
    by_norm = {}
    ambiguous = set()
    for i, key in zip(aux.index, aux[aux_key]):
        norm = _aux_norm(key)
        if norm in by_norm and aux.at[by_norm[norm], aux_key] != key:
            ambiguous.add(norm)  # dos registros distintos se escriben casi igual: no se adivina
        by_norm.setdefault(norm, i)
    aliases = {str(k).strip(): str(v).strip() for k, v in (aliases or {}).items()}

    def find_row(value):
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return None
        key = str(value).strip()
        if key in aliases and aliases[key] in exact:
            return exact[aliases[key]]
        if key in exact:
            return exact[key]
        norm = _aux_norm(key)
        return None if norm in ambiguous else by_norm.get(norm)

    lookup = {value: find_row(value) for value in dataframe[df_key].dropna().unique()}
    rows = [lookup.get(value) for value in dataframe[df_key]]
    unmatched = sorted(str(v) for v, i in lookup.items() if i is None)
    if unmatched:
        print(f"[AUX] {table}: {len(unmatched)} valores de {df_key} sin cruce: {unmatched[:50]}")
    dataframe = dataframe.copy()
    for src, dst in columns.items():
        values = pd.Series([None if i is None or aux.at[i, src] is None else str(aux.at[i, src]).strip()
                            for i in rows], index=dataframe.index, dtype=object)
        empty = (empty_values or {}).get(src, empty_value)
        if empty:
            matched = pd.Series([i is not None for i in rows], index=dataframe.index)
            blank = values.isna() | (values.astype(str).str.strip() == "")
            values = values.where(~(matched & blank), empty)
        # '.' = sin dato (como en el CSV). Con NULL el MERGE no empata y cada ejecución duplicaría esas filas
        dataframe[dst] = values.where(values.notna() & (values != ""), ".")
    if use_aux_name:
        dataframe[df_key] = [aux.at[i, aux_key] if i is not None else v for i, v in zip(rows, dataframe[df_key])]
    return dataframe
'''


def clean_enrichments(enrichments: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Solo los campos que usa el robot (la UI guarda además textos auxiliares)."""
    out = []
    for e in enrichments or []:
        cols = {str(k): str(v) for k, v in (e.get("columns") or {}).items() if k and v}
        if not (e.get("table") and e.get("df_key") and e.get("aux_key") and cols):
            continue
        out.append({
            "table": str(e["table"]), "df_key": str(e["df_key"]), "aux_key": str(e["aux_key"]), "columns": cols,
            "aliases": {str(k): str(v) for k, v in (e.get("aliases") or {}).items() if k and v},
            "use_aux_name": bool(e.get("use_aux_name", True)),
            "empty_values": {str(k): str(v) for k, v in (e.get("empty_values") or {}).items() if k in cols},
            "empty_value": (str(e["empty_value"]) if e.get("empty_value") not in (None, "") else None),
        })
    return out


def generate_product_python_report(
    report_code: str,
    select_mapping: Dict[str, str],
    use_currency_exchange: bool = False,
    currency_from: str = "USD",
    currency_to: str = "BOB",
    date_col: str = "",
    amount_col: str = "",
    converted_col: str = "",
    filter_rules: Optional[List[str]] = None,
    clean_rules: Optional[List[str]] = None,
    scale_factor: float = 1.0,
    data_frequency: str = "",
    enrichments: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Genera el archivo Python de reporte para Producto Python (Product_Base).

    Las columnas de fecha, monto y monto convertido salen del mapeo `select`
    (ej. valor -> monto_us genera monto_bs), no de nombres fijos.
    """
    enrichments = clean_enrichments(enrichments)
    imports = ["import re", "import pandas as pd"]
    if enrichments:
        imports = ["import os", "import re", "import unicodedata", "import pandas as pd",
                   "from sqlalchemy import create_engine"]
    if use_currency_exchange:
        imports.append("from models.product.tools.product_tools import CurrencyExchange")
    imports.append("from models.product.Product_Base import Product_Base")

    mapping = select_mapping or {
        "nv1": "categoria",
        "fecha": "tiempo",
        "valor": "valor",
    }
    select_lines = [f'        "{src}": "{dst}",' for src, dst in mapping.items() if src and dst]
    select_block = "\n".join(select_lines)
    if use_currency_exchange or scale_factor not in (None, 1, 1.0):
        names = currency_column_names(mapping, currency_to)
        date_col = date_col or names["date_col"]
        amount_col = amount_col or names["amount_col"]
        converted_col = converted_col or names["converted_col"]

    transform_body = [
        "        # Apply business transformations on the report dataframe",
    ]

    if scale_factor not in (None, 1, 1.0):
        transform_body.extend([
            f"        # El reporte viene expresado en {'miles' if scale_factor == 1000 else 'millones'} (título del documento).",
            "        # Descomenta si el producto debe publicarse en unidades:",
            f"        # dataframe['{amount_col}'] = dataframe['{amount_col}'] * {scale_factor:g}",
        ])

    post_clean: List[str] = []
    post_filter: List[str] = []
    if enrichments:
        from core.aux_tables import split_rules
        clean_rules, post_clean = split_rules(clean_rules, enrichments)
        filter_rules, post_filter = split_rules(filter_rules, enrichments)

    if clean_rules:
        transform_body.append("        # Clean bracketed codes or text normalization")
        for cr in clean_rules:
            transform_body.append(f"        {cr}")

    if filter_rules:
        transform_body.append("        # Filter out banners, reference rates or non-entity rows")
        for fr in filter_rules:
            transform_body.append(f"        {fr}")

    if enrichments:
        transform_body.extend([
            "        # Columnas de la tabla auxiliar (data_aux_prod): la migración no las trae",
            "        for enrichment in self.aux_enrichments:",
            "            dataframe = enrich_from_aux(dataframe, **enrichment)",
        ])
        if post_clean or post_filter:
            transform_body.append("        # Reglas sobre las columnas del catálogo o el nombre ya publicado")
            transform_body.extend(f"        {r}" for r in post_clean + post_filter)

    if use_currency_exchange:
        transform_body.extend([
            f"        min_date = dataframe['{date_col}'].min()",
            "        exchanger = CurrencyExchange(min_date=min_date)",
            f"        dataframe['{converted_col}'] = dataframe[['{amount_col}', '{date_col}']].apply(",
            "            lambda row: exchanger.get_currency_exchange(",
            f"                date={_period_end_py(date_col, data_frequency)},",
            f"                currency_from='{currency_from}',",
            f"                currency_to='{currency_to}',",
            f"                value=row['{amount_col}'],",
            "            ),",
            "            axis=1,",
            "        )",
        ])
    elif not clean_rules and not filter_rules and not enrichments:
        transform_body.append("        # Add regex cleaning, calculated columns or business rules here")

    transform_body.append("        return dataframe")
    transform_str = "\n".join(transform_body)
    aux_block = ""
    if enrichments:
        import pprint
        aux_block = "    aux_enrichments = " + pprint.pformat(enrichments, indent=4, width=110, sort_dicts=False).replace("\n", "\n    ") + "\n"

    return "\n".join(imports) + (AUX_ENRICH_CODE if enrichments else "") + f"""


class {report_code}(Product_Base):
    select = {{
{select_block}
    }}
{aux_block}
    def transform_report(self, dataframe: pd.DataFrame) -> pd.DataFrame:
{transform_str}
"""


def generate_product_star_report(
    report_code: str,
    select_mapping: Dict[str, str],
    dims: List[Dict[str, Any]],
) -> str:
    """Genera el archivo Python de reporte para Producto Estrella (select + dims + add_dim_cols)."""
    mapping = select_mapping or {
        "titulo1": "tipo_entidad",
        "nv1": "cuenta_nv1",
        "fecha": "tiempo",
        "valor": "saldo",
    }
    select_lines = [f'        "{src}": "{dst}",' for src, dst in mapping.items() if src and dst]
    select_block = "\n".join(select_lines)

    dim_blocks: List[str] = []
    dim_id_cols: List[str] = ["'id_tiempo'"]
    for d in dims or []:
        tname = (d.get("table_name") or "").strip()
        tcol = (d.get("table_col") or "").strip()
        dfcol = (d.get("df_col") or "").strip()
        if not (tname and tcol and dfcol):
            continue
        id_col = f"id_{tname[4:]}" if tname.startswith("dim_") else f"id_{tname}"
        if f"'{id_col}'" not in dim_id_cols:
            dim_id_cols.append(f"'{id_col}'")

        lines = [
            "        {",
            f"            'table_name': '{tname}',",
            f"            'table_col': '{tcol}',",
            f"            'df_col': '{dfcol}',",
        ]
        replaces = d.get("replaces") or {}
        if isinstance(replaces, dict) and replaces:
            lines.append("            'replaces': {")
            for k, v in replaces.items():
                lines.append(f"                {k!r}: {v!r},")
            lines.append("            },")
        lines.append("        },")
        dim_blocks.append("\n".join(lines))

    dims_block = "\n".join(dim_blocks) if dim_blocks else (
        "        # {\n"
        "        #     'table_name': 'dim_ejemplo',\n"
        "        #     'table_col': 'nombre',\n"
        "        #     'df_col': 'entidad',\n"
        "        # },"
    )

    # Identificar columna de hecho numérica probable
    fact_col = "saldo"
    for dst in mapping.values():
        if dst in ("saldo", "valor", "monto", "monto_bs", "monto_us"):
            fact_col = dst
            break
    final_cols = ", ".join(dim_id_cols + [f"'{fact_col}'"])

    return f"""import pandas as pd
from sqlalchemy import Engine
from models.product.Product_Base import Product_Base
from models.product.tools.product_tools import add_dim_cols


class {report_code}(Product_Base):
    select = {{
{select_block}
    }}

    dims = [
{dims_block}
    ]

    def transform_report(self, dataframe: pd.DataFrame, db_conn: Engine = None) -> pd.DataFrame:
        # Remove zero balances and clean subtotals if required
        if "{fact_col}" in dataframe.columns:
            dataframe = dataframe[dataframe["{fact_col}"] != 0.0].copy()

        # Enrich dataframe with dimension foreign keys (id_tiempo, dim_*, ...)
        dataframe = add_dim_cols(db_conn=db_conn, dataframe=dataframe, dims=self.dims)

        # Keep dimensional keys and fact measures for staging table (stg_<product_code>)
        target_cols = [{final_cols}]
        available_cols = [c for c in target_cols if c in dataframe.columns]
        dataframe = dataframe[available_cols]

        return dataframe
"""


FACT_NAME_HINTS = ("valor", "monto", "saldo", "tasa", "precio", "importe", "volumen", "cantidad")


def resolve_report_sources(engine, report_codes: List[str]) -> Dict[str, Dict[str, Any]]:
    """Fuente DBT real de cada reporte según platform_db.report.storage_table ('BCB;DATA_D_BO_...').

    Devuelve {code: {"source": "bcb", "table": "DATA_D_BO_...", "verified": bool}}. Sin BD o sin
    storage_table se usa la convención DATA_<code> y verified=False (hay que revisarlo a mano).
    """
    result: Dict[str, Dict[str, Any]] = {}
    rows: Dict[str, str] = {}
    codes = [c.strip() for c in report_codes or [] if c and c.strip()]
    if engine is not None and codes:
        try:
            with engine.connect() as conn:
                for code, st in conn.execute(
                    text("SELECT code, storage_table FROM report WHERE code = ANY(:c);"), {"c": codes}
                ).fetchall():
                    if st:
                        rows[code] = str(st).strip()
        except Exception:
            rows = {}
    for code in codes:
        st = rows.get(code, "")
        if ";" in st:
            schema, table = [x.strip() for x in st.split(";", 1)]
            result[code] = {"source": schema.lower(), "schema": schema, "table": table, "verified": True}
        elif st:
            result[code] = {"source": "database", "table": st, "verified": False}
        else:
            result[code] = {"source": "database", "table": f"DATA_{code}", "verified": False}
    return result


def _fact_columns(mapping: Dict[str, str], business_columns: Optional[List[Dict[str, str]]]) -> List[str]:
    """Columnas de hecho (numéricas) del producto, ya con su nombre de negocio."""
    facts: List[str] = []
    for col in business_columns or []:
        name = sanitize_identifier(col.get("name", ""))
        ctype = (col.get("type") or "").lower()
        if name and not name.startswith("orden_") and any(t in ctype for t in ("numeric", "float", "double", "int", "decimal", "real")):
            facts.append(name)
    if not facts and mapping.get("valor"):
        facts.append(sanitize_identifier(mapping["valor"]))
    if not facts:
        facts = [n for n in (sanitize_identifier(v) for v in mapping.values()) if n.startswith(FACT_NAME_HINTS)][:1]
    return facts or ["valor"]


def generate_dbt_schema_snippet(
    product_code: str,
    report_codes: List[str],
    product_type: str = "dbt",
    report_sources: Optional[Dict[str, Dict[str, Any]]] = None,
    aux_tables: Optional[List[str]] = None,
) -> str:
    """Genera el bloque YAML de sources para ./dbt/product/models/schema.yml."""
    sources: Dict[str, List[str]] = {}
    if product_type == "star":
        sources.setdefault("database", []).append(f"stg_{product_code}")
        sources.setdefault("public", []).append("dim_tiempo")
    else:
        src_map = report_sources or resolve_report_sources(None, report_codes)
        for rep in report_codes or []:
            info = src_map.get(rep.strip()) or {"source": "database", "table": f"DATA_{rep.strip()}"}
            tables = sources.setdefault(info["source"], [])
            if info["table"] not in tables:
                tables.append(info["table"])

    if aux_tables:
        sources["data_aux_prod"] = list(dict.fromkeys(aux_tables))
    if not sources:
        sources = {"database": ["DATA_D_BO_000000000_01"]}
    # El nombre del source va en minúsculas; el esquema, tal como está en la base (DBT distingue mayúsculas)
    schemas = {i["source"]: i.get("schema") or i["source"] for i in (report_sources or {}).values()}

    blocks = []
    for name, tables in sources.items():
        entries = "\n".join(f"      - name: {t}" for t in tables)
        blocks.append(f"  - name: {name}\n    schema: {schemas.get(name, name)}\n    tables:\n{entries}")
    unverified = [r for r, i in (report_sources or {}).items() if not i.get("verified")]
    note = ""
    if unverified:
        note = (
            "# REVISAR: no se encontró storage_table en platform_db para "
            + ", ".join(unverified) + "; se usó la convención DATA_<codigo>.\n"
        )
    return (
        "# Agrega solo las tablas que falten bajo cada source en ./dbt/product/models/schema.yml\n"
        + note + "sources:\n" + "\n".join(blocks) + "\n"
    )


def generate_dbt_mart_sql(
    product_code: str,
    report_codes: List[str],
    product_type: str = "dbt",
    business_columns: Optional[List[Dict[str, str]]] = None,
    dims: Optional[List[Dict[str, Any]]] = None,
    select_mappings: Optional[Dict[str, Dict[str, str]]] = None,
    report_sources: Optional[Dict[str, Dict[str, Any]]] = None,
    clean_rules: Optional[Dict[str, List[str]]] = None,
    filter_rules: Optional[Dict[str, List[str]]] = None,
    currency: Optional[Dict[str, Any]] = None,
    data_frequency: str = "",
    enrichments: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Genera el modelo incremental DBT en ./dbt/product/models/marts/<product_code>.sql.

    Las reglas de transform_report (limpieza y luego filtros, las mismas del producto Python) se traducen a
    CTEs con core.rules_sql; currency = {"from","to"} agrega la columna convertida con el TC del BCB."""
    from core.rules_sql import build_steps
    reps = [r.strip() for r in (report_codes or []) if r.strip()]
    if not reps:
        reps = ["D_BO_000000000_01"]

    if product_type == "star":
        dim_cols = []
        for d in dims or []:
            tname = (d.get("table_name") or "").strip()
            if tname:
                id_col = f"id_{tname[4:]}" if tname.startswith("dim_") else f"id_{tname}"
                if id_col not in dim_cols:
                    dim_cols.append(id_col)
        dim_select_new = "".join(f"        d.{c},\n" for c in dim_cols)
        dim_select_final = "".join(f"    {c},\n" for c in dim_cols)
        main_rep = reps[0]

        # Igual que DB_BO_000062: la tabla stg_<producto> la llena el nodo de carga (Python)
        # en cada ejecución; el modelo solo la une con dim_tiempo y la agrega a la tabla final.
        return f"""{{{{ config(materialized='incremental') }}}}

WITH new_data AS (
    SELECT
        d.id_tiempo,
        dim_tiempo.fecha AS tiempo,
{dim_select_new}        COALESCE(d.saldo, 0.0) AS saldo
    FROM {{{{ source('database', 'stg_{product_code}') }}}} d
    JOIN {{{{ source('public', 'dim_tiempo') }}}} dim_tiempo
        ON d.id_tiempo = dim_tiempo.id_tiempo
    {{% if is_incremental() %}}
    WHERE dim_tiempo.fecha > (SELECT COALESCE(MAX(tiempo), DATE '1900-01-01') FROM {{{{ this }}}})
    {{% endif %}}
)

SELECT
    '{main_rep}' AS robot,
    id_tiempo,
    tiempo,
{dim_select_final}    saldo,
    CURRENT_DATE AS fecha_creacion,
    NULL::text AS observations
FROM new_data
-- {product_code}
"""

    # Producto DBT estándar (SQL puro), con la misma forma que los marts reales (ej. DB_BO_000005)
    from core.aux_tables import split_rules
    enrichments = clean_enrichments(enrichments)
    src_map = report_sources or resolve_report_sources(None, reps)
    reserved = ("id", "robot", "fecha_creacion", "fecha_modificacion", "observations")
    ctes: List[str] = []
    selects: List[Any] = []
    all_dims: List[str] = []
    all_facts: List[str] = []
    rep_cols: Dict[str, List[str]] = {}
    warnings: List[str] = []
    for rep in reps:
        mapping = dict((select_mappings or {}).get(rep) or {}) or {"nv1": "nv1", "fecha": "tiempo", "valor": "valor"}
        date_src = next((src for src, dst in mapping.items() if sanitize_identifier(dst) == "tiempo"), None)
        if not date_src:
            date_src = "fecha" if "fecha" in mapping or not mapping else next(iter(mapping))
            mapping.setdefault(date_src, "tiempo")
        facts = _fact_columns(mapping, business_columns)
        col_exprs = []
        for src, dst in mapping.items():
            if not src or not dst:
                continue
            clean_dst = sanitize_identifier(dst)
            if clean_dst in reserved:
                continue
            col_exprs.append(f"{sanitize_identifier(src)} AS {clean_dst}")
            if clean_dst in facts:
                if clean_dst not in all_facts:
                    all_facts.append(clean_dst)
            elif clean_dst not in all_dims:
                all_dims.append(clean_dst)
        info = src_map.get(rep) or {"source": "database", "table": f"DATA_{rep}", "verified": False}
        check = "" if info.get("verified") else "    -- REVISAR: source/tabla no verificados en platform_db.report.storage_table\n"
        cte_name = sanitize_identifier(rep)
        ctes.append(
            f"{cte_name} AS (\n{check}    SELECT\n        "
            + ",\n        ".join(col_exprs)
            + f"\n    FROM {{{{ source('{info['source']}', '{info['table']}') }}}}\n"
            + "    {% if is_incremental() %}\n"
            + f"    WHERE {sanitize_identifier(date_src)} > (SELECT COALESCE(MAX(tiempo), DATE '1900-01-01') FROM {{{{ this }}}})\n"
            + "    {% endif %}\n)"
        )
        # Reglas de limpieza y filtros (mismo orden que Product_Base) + tipo de cambio, como CTEs encadenadas
        base_cols = [sanitize_identifier(d) for s_, d in mapping.items()
                     if s_ and d and sanitize_identifier(d) not in reserved]
        clean_pre, clean_post = split_rules((clean_rules or {}).get(rep), enrichments)
        filt_pre, filt_post = split_rules((filter_rules or {}).get(rep), enrichments)
        rep_enrich = [e for e in enrichments if e["df_key"] in base_cols]
        cur = None
        if currency:
            names = currency_column_names(mapping, currency.get("to", "USD"))
            cur = {"from": currency.get("from", "BOB"), "to": currency.get("to", "USD"),
                   "amount_col": currency.get("amount_col") or names["amount_col"],
                   "converted_col": currency.get("converted_col") or names["converted_col"],
                   "date_col": names["date_col"]}
        steps = build_steps(cte_name, cte_name, base_cols, facts, clean_pre + filt_pre, cur, data_frequency,
                            enrichments=rep_enrich, post_rules=clean_post + filt_post)
        for r in steps["untranslated"]:
            warnings.append(f"{rep}: {r}")
        ctes.extend(steps["ctes"])
        for c in steps["new_dims"]:
            if c not in all_dims:
                all_dims.append(c)
        for c in steps["new_facts"]:
            if c not in all_facts:
                all_facts.append(c)
        rep_cols[rep] = steps["cols"]
        selects.append((rep, steps["last"]))

    # Columnas que ningún reporte conserva (ej. la dimensión y el hecho que el pivot pasó a columnas)
    all_dims = [c for c in all_dims if any(c in cols for cols in rep_cols.values())]
    all_facts = [c for c in all_facts if any(c in cols for cols in rep_cols.values())]
    if "tiempo" not in all_dims:
        all_dims.append("tiempo")
    # Columnas del producto que nadie aporta (faltan en la migración): existen vacías, como en el producto Python
    empty_types: Dict[str, str] = {}
    for col in business_columns or []:
        name = sanitize_identifier(col.get("name", ""))
        if not name or name in reserved or name in all_dims or name in all_facts:
            continue
        numeric = _is_numeric_type(col.get("type", "")) and not name.startswith("orden_")
        empty_types[name] = "numeric" if numeric else ("integer" if _is_numeric_type(col.get("type", "")) else "text")
        (all_facts if numeric else all_dims).append(name)
    if not all_facts:
        all_facts = ["valor"]

    # Un reporte sin alguna columna del producto la aporta como NULL (la UNION necesita las mismas columnas)
    union_sql = "\n    UNION ALL\n".join(
        f"    SELECT '{rep}' AS robot, "
        + ", ".join(c if c in rep_cols.get(rep, all_dims + all_facts) else f"NULL::{empty_types[c]} AS {c}" if c in empty_types else f"NULL AS {c}" for c in all_dims + all_facts)
        + f" FROM {cte}"
        for rep, cte in selects
    )
    warn_sql = ""
    if warnings:
        warn_sql = ("-- REVISAR: reglas de transform_report sin traducción automática a SQL (aplicarlas a mano):\n"
                    + "\n".join(f"--   {w}" for w in warnings) + "\n\n")
    dims_sql = ",\n        ".join(all_dims)
    facts_sql = ",\n        ".join(f"SUM({f}) AS {f}" for f in all_facts)
    group_sql = ", ".join(all_dims)
    ctes_sql = ",\n\n".join(ctes)

    return f"""{{{{ config(materialized='incremental') }}}}

{warn_sql}WITH {ctes_sql},

all_data AS (
{union_sql}
),

final AS (
    SELECT
        STRING_AGG(DISTINCT robot, ';') AS robot,
        {dims_sql},
        {facts_sql},
        CURRENT_DATE AS fecha_creacion,
        NULL::text AS observations
    FROM all_data
    GROUP BY {group_sql}
)

SELECT * FROM final
-- {product_code}
"""


def generate_product_dag(
    product_code: str,
    product_type: str = "python",
    connection_id: str = "platform_db",
) -> str:
    """Genera el archivo DAG de Airflow según la plantilla oficial del tipo de producto."""
    template_module = DAG_TEMPLATE_MAP.get(product_type, DAG_TEMPLATE_MAP["python"])
    return f"""import sys
sys.path.append('/home/datax/platform_project')

from airflow import DAG
from airflow.example_dags.plugins.workday import AfterWorkdayTimetable
from airflow.utils.dates import days_ago
from {template_module} import create_dag


default_args = {{
    'owner': 'datax',
    'start_date': days_ago(0),
    'timetable': AfterWorkdayTimetable(),
    'email_on_failure': False,
    'email_on_success': False,
    'email_on_retry': False,
    'retries': 0,
}}

dag = DAG(
    '{product_code}',
    schedule_interval=None,
    default_args=default_args,
    tags=['product'],
    catchup=False,
    max_active_runs=1,
)

create_dag(dag, connection_id='{connection_id}', id_dag='{product_code}')
"""


def save_product_files(
    repo_path: str,
    product_code: str,
    product_type: str,
    sql_skeleton: str = "",
    report_scripts: Optional[Dict[str, str]] = None,
    dbt_mart_sql: str = "",
    dag_py: str = "",
    save_dag: bool = False,
    overwrite: bool = False,
) -> Dict[str, Any]:
    """Guarda los artefactos del producto en el repositorio elegido.

    Si algún archivo ya existe y overwrite=False no escribe nada y devuelve la lista
    en `existing_files` para que el usuario confirme (protege los productos en producción).
    """
    if not repo_path or not os.path.isdir(repo_path):
        return {"success": False, "error": f"El repositorio no existe: {repo_path}", "saved_files": []}

    saved_files: List[str] = []
    country = extract_country_from_product_code(product_code).lower()

    if not overwrite:
        planned: List[str] = []
        prod_dir = os.path.join(repo_path, "models", "product", product_code)
        if product_type in ("python", "star"):
            if product_type == "python" and sql_skeleton.strip():
                planned.append(os.path.join(prod_dir, f"{product_code}.sql"))
            planned += [
                os.path.join(prod_dir, f"{r.strip()}.py")
                for r, c in (report_scripts or {}).items() if r.strip() and c.strip()
            ]
        if product_type in ("dbt", "star") and dbt_mart_sql.strip():
            planned.append(os.path.join(repo_path, "dbt", "product", "models", "marts", f"{product_code}.sql"))
        if save_dag and dag_py.strip():
            dag_dir = os.path.dirname(_find_dag_file(repo_path, product_code) or "") or os.path.join(repo_path, "dags", country, "product")
            planned.append(os.path.join(dag_dir, f"{product_code}.py"))
        existing = [f for f in planned if os.path.isfile(f)]
        if existing:
            return {
                "success": False,
                "needs_confirmation": True,
                "error": f"{len(existing)} archivo(s) de {product_code} ya existen en el repositorio y se sobrescribirían.",
                "existing_files": [os.path.relpath(f, repo_path).replace("\\", "/") for f in existing],
                "saved_files": [],
            }

    # 1. Carpeta models/product/<product_code>/ (para Python y Estrella)
    if product_type in ("python", "star"):
        prod_dir = os.path.join(repo_path, "models", "product", product_code)
        os.makedirs(prod_dir, exist_ok=True)

        if product_type == "python" and sql_skeleton.strip():
            sql_path = os.path.join(prod_dir, f"{product_code}.sql")
            with open(sql_path, "w", encoding="utf-8") as f:
                f.write(sql_skeleton)
            saved_files.append(sql_path)

        for rep_code, py_content in (report_scripts or {}).items():
            if not rep_code.strip() or not py_content.strip():
                continue
            py_path = os.path.join(prod_dir, f"{rep_code.strip()}.py")
            with open(py_path, "w", encoding="utf-8") as f:
                f.write(py_content)
            saved_files.append(py_path)

    # 2. Modelo DBT (para DBT y Estrella)
    if product_type in ("dbt", "star") and dbt_mart_sql.strip():
        marts_dir = os.path.join(repo_path, "dbt", "product", "models", "marts")
        os.makedirs(marts_dir, exist_ok=True)
        mart_path = os.path.join(marts_dir, f"{product_code}.sql")
        with open(mart_path, "w", encoding="utf-8") as f:
            f.write(dbt_mart_sql)
        saved_files.append(mart_path)

    # 3. Archivo DAG opcional
    if save_dag and dag_py.strip():
        # Reusar la carpeta real del país (V1 usa dags/BO/product en mayúsculas)
        existing_dag = _find_dag_file(repo_path, product_code)
        country_dirs = [d for d in (os.listdir(os.path.join(repo_path, "dags")) if os.path.isdir(os.path.join(repo_path, "dags")) else []) if d.lower() == country]
        dag_dir = (
            os.path.dirname(existing_dag) if existing_dag
            else os.path.join(repo_path, "dags", country_dirs[0] if country_dirs else country.upper(), "product")
        )
        os.makedirs(dag_dir, exist_ok=True)
        dag_path = os.path.join(dag_dir, f"{product_code}.py")
        with open(dag_path, "w", encoding="utf-8") as f:
            f.write(dag_py)
        saved_files.append(dag_path)

    return {
        "success": True,
        "product_code": product_code,
        "product_type": product_type,
        "saved_files": saved_files,
        "message": f"{len(saved_files)} archivo(s) guardado(s) correctamente para {product_code}.",
    }

