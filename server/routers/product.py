"""Router FastAPI para la Fase 4: Robots de Producto (Python, DBT y Modelo Estrella)."""

import re
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from server.dependencies import get_current_config, get_engine, get_data_engine
from server.utils.logger_stream import log_manager
from core.deployer import trigger_dag_on_server
from core.migrator_product import (
    MANDATORY_PRODUCT_COLUMNS,
    extract_country_from_product_code,
    scan_products_in_repo,
    load_product_files,
    list_db_products,
    list_migrated_reports,
    inspect_report_source_columns,
    profile_report_data,
    list_dimension_tables,
    generate_product_sql,
    generate_product_python_report,
    generate_product_star_report,
    generate_dbt_schema_snippet,
    generate_dbt_mart_sql,
    generate_product_dag,
    save_product_files,
    resolve_report_sources,
    currency_column_names,
    load_report_sample,
    apply_product_rules,
    check_merge_keys,
    sanitize_identifier,
)
from core.product_csv import (
    FREE_PERIODS,
    generate_csv_sql,
    validate_csv_sql,
    build_plus_sql,
    build_free_sql,
    generate_registration_sql,
    preview_on_database,
    simulate_locally,
    presentation_name,
)

router = APIRouter(prefix="/api/product", tags=["Robots de Producto"])


class BusinessColumn(BaseModel):
    name: str
    type: str = "text"


class DimensionLink(BaseModel):
    table_name: str
    table_col: str
    df_col: str
    replaces: Optional[Dict[str, str]] = Field(default_factory=dict)


class GenerateProductRequest(BaseModel):
    product_code: str
    product_type: str = "python"  # "python" | "dbt" | "star"
    reports: List[str] = Field(default_factory=list)
    business_columns: List[BusinessColumn] = Field(default_factory=list)
    select_mappings: Dict[str, Dict[str, str]] = Field(default_factory=dict)
    filter_rules: Optional[Dict[str, List[str]]] = Field(default_factory=dict)
    clean_rules: Optional[Dict[str, List[str]]] = Field(default_factory=dict)
    dims: List[DimensionLink] = Field(default_factory=list)
    use_currency_exchange: bool = False
    currency_from: str = "USD"
    currency_to: str = "BOB"
    data_frequency: str = ""  # para el TC del último día del periodo
    connection_id: str = "platform_db"
    scale_factors: Dict[str, float] = Field(default_factory=dict)


class SaveProductRequest(BaseModel):
    product_code: str
    product_type: str = "python"
    sql_skeleton: str = ""
    report_scripts: Dict[str, str] = Field(default_factory=dict)
    dbt_mart_sql: str = ""
    dag_py: str = ""
    save_dag: bool = False
    target_repo: str = "v1"  # "v1" (old_repo) | "v2" (new_repo)
    overwrite: bool = False  # True solo después de que el usuario confirme sobrescribir


class TriggerProductDagRequest(BaseModel):
    dag_id: str
    report_code: str
    from_date: str
    host: Optional[str] = None
    port: Optional[int] = 22
    username: Optional[str] = None
    password: Optional[str] = None


def _validate_product_code(code: str) -> str:
    clean = (code or "").strip().upper()
    if not clean or not re.match(r"^[A-Z0-9_]+$", clean):
        raise HTTPException(
            status_code=400,
            detail="Código de producto inválido. Use formato estándar como DB_BO_000062.",
        )
    return clean


@router.get("/overview")
def get_product_overview():
    """Devuelve productos existentes en V2/V1, catálogo en BD, reportes migrados y dimensiones."""
    cfg = get_current_config()
    engine = get_engine()

    v2_products = scan_products_in_repo(cfg.get("new_repo", ""))
    v1_products = scan_products_in_repo(cfg.get("old_repo", ""))
    db_catalog = list_db_products(engine)
    available_reports = list_migrated_reports(engine=engine, new_repo_path=cfg.get("new_repo", ""))
    dimensions = list_dimension_tables(engine=engine)

    return {
        "v2_products": v2_products,
        "v1_products": v1_products,
        "db_catalog": db_catalog,
        "available_reports": available_reports,
        "dimensions": dimensions,
        "mandatory_columns": MANDATORY_PRODUCT_COLUMNS,
    }


@router.get("/load")
def load_existing_product(product_code: str, source: str = "v2"):
    """Carga archivos existentes de un producto desde V2 (new_repo) o V1 (old_repo)."""
    code = _validate_product_code(product_code)
    cfg = get_current_config()
    repo_path = cfg.get("old_repo", "") if source == "v1" else cfg.get("new_repo", "")
    data = load_product_files(repo_path, code)
    if not data.get("found"):
        raise HTTPException(
            status_code=404,
            detail=f"No se encontraron archivos para {code} en {source.upper()} ({repo_path})",
        )
    data["source"] = source
    data["schema_yml_snippet"] = generate_dbt_schema_snippet(
        product_code=code,
        report_codes=data.get("reports", []),
        product_type=data.get("product_type", "python"),
        report_sources=resolve_report_sources(get_engine(), data.get("reports", [])),
    )
    return data


@router.get("/report-columns/{report_code}")
def get_report_columns(report_code: str):
    """Inspecciona columnas de un reporte origen (Postgres -> migration SQL -> conversion SQLite)."""
    cfg = get_current_config()
    engine = get_engine()
    return inspect_report_source_columns(
        report_code=report_code,
        engine=engine,
        new_repo_path=cfg.get("new_repo", ""),
    )


@router.get("/profile-report/{report_code}")
def profile_report_endpoint(report_code: str):
    """Perfilador inteligente que infiere nombres de columnas, factor de escala y filtros de negocio automáticamente."""
    cfg = get_current_config()
    plat_engine = get_engine()
    country = extract_country_from_product_code(report_code)
    data_engine = get_data_engine(country=country)

    return profile_report_data(
        report_code=report_code,
        engine=plat_engine,
        data_engine=data_engine,
        new_repo_path=cfg.get("new_repo", ""),
        old_repo_path=cfg.get("old_repo", ""),
    )


@router.post("/generate")
def generate_product_artifacts(req: GenerateProductRequest):
    """Genera todos los artefactos de código para Producto Python, DBT o Estrella."""
    code = _validate_product_code(req.product_code)
    ptype = req.product_type.strip().lower()
    if ptype not in ("python", "dbt", "star"):
        raise HTTPException(status_code=400, detail="product_type debe ser 'python', 'dbt' o 'star'.")

    reports = [r.strip() for r in req.reports if r.strip()]
    biz_cols = [c.model_dump() for c in req.business_columns]
    dims_list = [d.model_dump() for d in req.dims]

    sql_skeleton = ""
    report_scripts: Dict[str, str] = {}
    dbt_mart_sql = ""
    schema_yml_snippet = ""

    if ptype == "python":
        target_reports = reports or ["D_BO_000000001_01"]
        if req.use_currency_exchange:
            # La columna convertida (ej. monto_bs) debe existir en la tabla del producto
            existing = {c.get("name", "").strip().lower() for c in biz_cols}
            for rep in target_reports:
                conv = currency_column_names(req.select_mappings.get(rep) or {}, req.currency_to)["converted_col"]
                if conv not in existing:
                    biz_cols.append({"name": conv, "type": "numeric"})
                    existing.add(conv)
        sql_skeleton = generate_product_sql(code, biz_cols)
        for rep in target_reports:
            mapping = req.select_mappings.get(rep) or {}
            frs = (req.filter_rules or {}).get(rep) or []
            crs = (req.clean_rules or {}).get(rep) or []
            report_scripts[rep] = generate_product_python_report(
                report_code=rep,
                select_mapping=mapping,
                use_currency_exchange=req.use_currency_exchange,
                currency_from=req.currency_from,
                currency_to=req.currency_to,
                filter_rules=frs,
                clean_rules=crs,
                scale_factor=float((req.scale_factors or {}).get(rep) or 1.0),
                data_frequency=req.data_frequency,
            )
    elif ptype == "dbt":
        sources = resolve_report_sources(get_engine(), reports)
        schema_yml_snippet = generate_dbt_schema_snippet(code, reports, product_type="dbt", report_sources=sources)
        dbt_mart_sql = generate_dbt_mart_sql(
            product_code=code,
            report_codes=reports,
            product_type="dbt",
            business_columns=biz_cols,
            select_mappings=req.select_mappings,
            report_sources=sources,
            clean_rules=req.clean_rules,
            filter_rules=req.filter_rules,
            currency={"from": req.currency_from, "to": req.currency_to} if req.use_currency_exchange else None,
            data_frequency=req.data_frequency,
        )
    elif ptype == "star":
        target_reports = reports or ["D_BO_000000001_01"]
        for rep in target_reports:
            mapping = req.select_mappings.get(rep) or {}
            report_scripts[rep] = generate_product_star_report(
                report_code=rep,
                select_mapping=mapping,
                dims=dims_list,
            )
        schema_yml_snippet = generate_dbt_schema_snippet(code, reports, product_type="star")
        dbt_mart_sql = generate_dbt_mart_sql(
            product_code=code,
            report_codes=reports,
            product_type="star",
            business_columns=biz_cols,
            dims=dims_list,
            select_mappings=req.select_mappings,
        )

    dag_py = generate_product_dag(
        product_code=code,
        product_type=ptype,
        connection_id=req.connection_id or "platform_db",
    )

    return {
        "product_code": code,
        "country": extract_country_from_product_code(code),
        "product_type": ptype,
        "sql_skeleton": sql_skeleton,
        "report_scripts": report_scripts,
        "dbt_mart_sql": dbt_mart_sql,
        "schema_yml_snippet": schema_yml_snippet,
        "dag_py": dag_py,
    }


@router.post("/save")
def save_product_artifacts(req: SaveProductRequest):
    """Guarda los archivos generados/editados del producto en el repositorio (V1 por defecto o V2)."""
    code = _validate_product_code(req.product_code)
    ptype = req.product_type.strip().lower()
    if ptype not in ("python", "dbt", "star"):
        raise HTTPException(status_code=400, detail="product_type inválido.")

    cfg = get_current_config()
    target_repo_choice = (req.target_repo or "v1").strip().lower()
    if target_repo_choice == "v1":
        repo_path = cfg.get("old_repo", "")
    else:
        repo_path = cfg.get("new_repo", "")

    if not repo_path:
        repo_path = cfg.get("old_repo", "") or cfg.get("new_repo", "")

    res = save_product_files(
        repo_path=repo_path,
        product_code=code,
        product_type=ptype,
        sql_skeleton=req.sql_skeleton,
        report_scripts=req.report_scripts,
        dbt_mart_sql=req.dbt_mart_sql,
        dag_py=req.dag_py,
        save_dag=req.save_dag,
        overwrite=req.overwrite,
    )
    if res.get("needs_confirmation"):
        raise HTTPException(
            status_code=409,
            detail={"message": res["error"], "existing_files": res.get("existing_files", [])},
        )
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error", "Error al guardar archivos de producto."))
    res["target_repo"] = target_repo_choice
    res["repo_path"] = repo_path
    return res


@router.post("/trigger-dag")
async def trigger_product_dag(req: TriggerProductDagRequest):
    """Dispara el DAG de producto en Airflow con payload {'code': report_code, 'from': from_date}."""
    cfg = get_current_config()
    host = req.host or cfg["ssh_host"]
    port = req.port or cfg["ssh_port"]
    user = req.username or cfg["ssh_user"]
    pwd = req.password or cfg["ssh_pass"]

    if not pwd:
        raise HTTPException(status_code=400, detail="Contraseña SSH requerida para disparar el DAG.")

    if not re.match(r"^\d{4}-\d{2}-\d{2}$", (req.from_date or "").strip()):
        raise HTTPException(status_code=400, detail="El campo 'from_date' debe tener formato YYYY-MM-DD.")

    conf = {
        "code": req.report_code.strip(),
        "from": req.from_date.strip(),
    }

    await log_manager.broadcast(
        f"Disparando DAG de producto {req.dag_id} en {host} (code={conf['code']}, from={conf['from']})...",
        "info",
        "product",
    )

    res = trigger_dag_on_server(
        host=host,
        port=port,
        username=user,
        password=pwd,
        remote_base_path="/home/datax-pds/datax/data-processing-platform-dev",
        dag_id=req.dag_id.strip(),
        conf=conf,
    )

    for line in res.get("logs", []):
        await log_manager.broadcast(line, "info" if res.get("success") else "error", "product")

    return res



class CsvPreviewRequest(BaseModel):
    product_code: str
    product_name: str = ""
    data_frequency: str = "mensual"
    reports: List[str] = Field(default_factory=list)
    business_columns: List[BusinessColumn] = Field(default_factory=list)
    select_mappings: Dict[str, Dict[str, str]] = Field(default_factory=dict)
    filter_rules: Optional[Dict[str, List[str]]] = Field(default_factory=dict)
    clean_rules: Optional[Dict[str, List[str]]] = Field(default_factory=dict)
    aliases: Dict[str, str] = Field(default_factory=dict)
    csv_sql: str = ""  # vacío = usar el generado
    include_time_parts: bool = True
    csv_options: Optional[Dict[str, Any]] = Field(default_factory=dict)  # mes con nombre, columna Tiempo, orden, orden de columnas
    # Columna convertida con el TC del BCB (ej. base_us = base_bs ÷ TC): {"from","to","amount_col","converted_col"}
    currency: Optional[Dict[str, str]] = None
    limit: int = 50


@router.post("/csv-preview")
def csv_preview(req: CsvPreviewRequest):
    """Genera/valida el csv_sql y muestra el resultado plus/free. SOLO LECTURA: no inserta ni sube nada."""
    out = _csv_preview(req, max(1, min(int(req.limit or 50), 500)))
    out.pop("_product_sample", None)
    return out


def _csv_preview(req: CsvPreviewRequest, limit: int):
    import pandas as pd

    code = _validate_product_code(req.product_code)
    cfg = get_current_config()
    biz = [c.model_dump() for c in req.business_columns]

    generated = generate_csv_sql(code, biz, req.aliases, req.data_frequency, req.include_time_parts, req.csv_options)
    csv_sql = (req.csv_sql or "").strip() or generated
    validation = validate_csv_sql(csv_sql, code, biz, req.data_frequency)

    country = extract_country_from_product_code(code)
    plat_engine = get_engine()
    data_engine = get_data_engine(country=country)

    preview = preview_on_database(data_engine, code, csv_sql, req.data_frequency, limit)
    product_sample = pd.DataFrame()
    sources: Dict[str, str] = {}
    currency_info: Dict[str, Any] = {}
    if preview is None:
        # La tabla del producto aún no existe: se arma con la muestra de cada reporte + sus reglas
        frames = []
        for rep in req.reports:
            # Comparación (limit grande): tabla completa; vista previa normal: muestra de 2000 filas
            df_rep, src = load_report_sample(rep, plat_engine, data_engine, cfg.get("new_repo", ""), cfg.get("old_repo", ""),
                                             max_rows=None if limit >= 100_000 else 2000)
            sources[rep] = src
            if df_rep is None or df_rep.empty:
                continue
            df_t, _err = apply_product_rules(
                df_rep, req.select_mappings.get(rep) or {}, (req.clean_rules or {}).get(rep), (req.filter_rules or {}).get(rep)
            )
            cur = req.currency or {}
            if cur.get("amount_col") and cur.get("converted_col"):
                # Como el robot (CurrencyExchange va después de las reglas), con el TC de DB_DATA_CORE. Solo lectura.
                from core.published_compare import convert_currency, core_engine_from
                currency_info[rep] = convert_currency(
                    df_t, cur.get("date_col") or "tiempo", cur["amount_col"], cur["converted_col"],
                    cur.get("from", "BOB"), cur.get("to", "USD"), core_engine_from(plat_engine), req.data_frequency)
            df_t.insert(0, "robot", rep)
            frames.append(df_t)
        names = [c["name"] for c in biz]
        if frames:
            product_sample = pd.concat(frames, ignore_index=True)
            for n in names:
                if n not in product_sample.columns:
                    product_sample[n] = None
            product_sample = product_sample[["robot"] + [n for n in names if n != "robot"]]
            for c in biz:  # la tabla real tiene tipos: numeric/integer no llegan como texto
                ctype = (c.get("type") or "").lower()
                if c["name"] in product_sample.columns and any(t in ctype for t in ("numeric", "int", "float", "double", "decimal", "real")):
                    product_sample[c["name"]] = pd.to_numeric(product_sample[c["name"]], errors="coerce")
            if len(frames) > 1:
                product_sample = _simulate_merge(product_sample, biz)
        else:
            product_sample = pd.DataFrame(columns=["robot"] + names)
        preview = simulate_locally(code, product_sample, csv_sql, req.data_frequency, limit)
        preview["sources"] = sources
        if currency_info:
            preview["currency"] = currency_info
        preview["note"] = (
            f'La tabla database."{code}" no existe (o no hay conexión a DATA_DB_{country}); '
            "se simuló en memoria con la muestra de cada reporte aplicando su select y reglas. "
            "La simulación usa SQLite: funciones propias de PostgreSQL pueden no traducirse."
        )
        preview["merge_check"] = check_merge_keys(product_sample, biz)

    return {
        "product_code": code,
        "csv_sql": csv_sql,
        "generated_csv_sql": generated,
        "is_custom": csv_sql != generated,
        "validation": validation,
        "plus_sql": build_plus_sql(csv_sql),
        "free_sql_template": build_free_sql(csv_sql, "<free_date>"),
        "free_sql": build_free_sql(csv_sql, preview.get("free_date") or "<free_date>"),
        "free_periods": FREE_PERIODS.get((req.data_frequency or "").lower().strip()),
        "registration_sql": generate_registration_sql(code, req.product_name, req.data_frequency, csv_sql, req.reports),
        "preview": preview,
        "read_only": True,
        "_product_sample": product_sample,  # uso interno (comparación); no se devuelve al cliente
    }


# ---------------------------------------------------------------------------
# Sugerencia de nombres (especificación -> productos existentes -> patrones -> IA)
# ---------------------------------------------------------------------------

class SuggestNamesRequest(BaseModel):
    report_code: str
    use_ai: bool = True


@router.post("/suggest-names")
def suggest_names_endpoint(req: SuggestNamesRequest):
    """Propone nombre de negocio + alias por columna de la tabla de migración. No escribe nada."""
    from core.column_naming import suggest_column_names, remap_rules
    from core.token_tracker import record_token_usage

    code = (req.report_code or "").strip().upper()
    if not re.match(r"^D_[A-Z]{2}_\d+_\d+$", code):
        raise HTTPException(status_code=400, detail="Código de reporte inválido (ej. D_BO_000000572_01).")
    cfg = get_current_config()
    repos = [cfg.get("new_repo", ""), cfg.get("old_repo", "")]
    plat_engine = get_engine()
    data_engine = get_data_engine(country=extract_country_from_product_code(code))

    df, source = load_report_sample(code, plat_engine, data_engine, repos[0], repos[1])

    # Lo publicado en DB_DATA_CORE (herramienta interna de cubos), solo lectura. Sin red simplemente no hay comparación.
    published, published_error = None, None
    if plat_engine is not None and data_engine is not None:
        try:
            from core.published_compare import compare_report
            published = compare_report(code, plat_engine, data_engine, repos)
            if not published.get("ok"):
                published_error, published = published.get("message"), None
        except Exception as exc:
            published_error = f"No se pudo consultar lo publicado: {type(exc).__name__}: {str(exc)[:160]}"
    result = suggest_column_names(code, df, repos, use_ai=req.use_ai, api_key=cfg.get("gemini_api_key", ""),
                                  published=published)
    comparison = None
    if published:
        from core.published_compare import judge_suggestions
        # Línea base: qué habría sugerido la herramienta SIN mirar DB_DATA_CORE (y sin IA, para no gastar otra llamada)
        own = suggest_column_names(code, df, repos, use_ai=False)
        def acc(verdicts):
            dims = [v for v in verdicts if v["kind"] == "dimension"]
            hits = sum(1 for v in dims if v["verdict"] in ("igual", "igual (excluida)"))
            return {"dimensions": len(dims), "hits": hits, "pct": round(100 * hits / len(dims)) if dims else None}
        own_v = judge_suggestions(own["suggestions"], published)
        final_v = judge_suggestions(result["suggestions"], published)
        comparison = {"without_published": acc(own_v), "final": acc(final_v),
                      "verdicts_without_published": own_v, "verdicts_final": final_v}
    if result.get("token_usage"):
        record_token_usage(module="product", action="suggest_names", usage=result["token_usage"], report_code=code)

    included = [s for s in result["suggestions"] if s.get("include", True)]
    mapping = {s["src"]: s["name"] for s in included}

    # Reglas del perfilador (Total, códigos [101]) traducidas a los nombres nuevos
    profile = profile_report_data(code, plat_engine, data_engine, repos[0], repos[1])
    rename = {old: mapping[src] for src, old in (profile.get("select_mappings") or {}).items() if src in mapping}
    dropped = {old for src, old in (profile.get("select_mappings") or {}).items() if src not in mapping}
    keep = lambda rule: not any(f"'{d}'" in rule for d in dropped)
    clean_rules = [r for r in remap_rules(profile.get("clean_rules") or [], rename) if keep(r)]
    filter_rules = [r for r in remap_rules(profile.get("filter_rules") or [], rename) if keep(r)]

    def col_type(src: str, name: str) -> str:
        if src.lower() == "fecha" or name == "tiempo":
            return "date"
        if src.lower() == "valor":
            return "numeric"
        return "text"

    business_columns = [{"name": s["name"], "type": col_type(s["src"], s["name"])} for s in included]
    aliases = {s["name"]: s["alias"] for s in included}
    for b in profile.get("business_columns") or []:
        if b["name"].startswith("orden_"):
            new = "orden_" + rename.get(b["name"][6:], b["name"][6:])
            if any(f"'{new}'" in r for r in clean_rules):
                business_columns.append({"name": new, "type": "integer"})
                aliases[new] = f"Orden {aliases.get(new[6:], new[6:])}"

    transformed, rules_error = apply_product_rules(df, mapping, clean_rules, filter_rules)
    duplicate_check = check_merge_keys(transformed, business_columns)

    return {
        **result,
        "published_error": published_error,
        "comparison": comparison,
        "sample_source": source,
        "sample_rows": int(len(df)),
        "select_mapping": mapping,
        "pairs": [{"src": k, "dst": v} for k, v in mapping.items()],
        "business_columns": business_columns,
        "aliases": aliases,
        # Guardadas en la tabla del producto pero ocultas en el CSV (ej. nv1 constante = nombre de la jerarquía)
        "csv_hidden": [s["name"] for s in included if s.get("csv_hidden")],
        "filter_rules": filter_rules,
        "clean_rules": clean_rules,
        "rules_error": rules_error,
        "duplicate_check": duplicate_check,
        "detected_totals": {rename.get(k, k): v for k, v in (profile.get("detected_totals") or {}).items()},
        "total_group_labels": {rename.get(k, k): v for k, v in (profile.get("total_group_labels") or {}).items()},
        "detected_scale": profile.get("detected_scale"),
        "scale_factor": profile.get("scale_factor"),
    }


@router.get("/specs")
def list_product_specs():
    """Especificaciones de diseño importadas (output/product_specs.json)."""
    from core.product_specs import load_specs, SPECS_PATH
    from core.transform_dictionary import load_dictionary
    specs = load_specs()
    dictionary = load_dictionary()
    return {
        "count": len(specs),
        "path": SPECS_PATH,
        "dictionary": {
            "cubes": len(dictionary.get("cubes", [])),
            "reports": sum(len(c["reports"]) for c in dictionary.get("cubes", [])),
            "transforms": len(dictionary.get("transforms", {})),
            "imported_at": dictionary.get("imported_at"),
            "source": dictionary.get("source"),
        } if dictionary else None,
        "specs": [
            {"report_code": k, "db_code": v.get("db_code"), "report_name": v.get("report_name"),
             "sheet": v.get("sheet"), "has_mapping": bool(v.get("mapping"))}
            for k, v in sorted(specs.items())
        ],
    }


@router.post("/specs/import")
async def import_product_specs(file: UploadFile = File(...)):
    """Importa un Excel de especificaciones (bloques 'Codigo Tabla:') o el Diccionario de Transformaciones
    (hoja 'Plan Maestro de Cubos'). Solo guarda el JSON local en output/."""
    import os
    import tempfile
    from core.product_specs import parse_spec_workbook, save_specs
    from core.transform_dictionary import is_transform_workbook, parse_transform_workbook, save_dictionary

    if not (file.filename or "").lower().endswith((".xlsx", ".xlsm", ".xls")):
        raise HTTPException(status_code=400, detail="Sube un archivo Excel (.xlsx).")
    data = await file.read()
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(file.filename)[1])
    try:
        tmp.write(data)
        tmp.close()
        if is_transform_workbook(tmp.name):
            parsed = parse_transform_workbook(tmp.name)
            if not parsed["cubes"]:
                raise HTTPException(status_code=400, detail="La hoja 'Plan Maestro de Cubos' no tiene reportes reconocibles.")
            res = save_dictionary(parsed, file.filename)
            res["kind"] = "diccionario"
            return res
        specs = parse_spec_workbook(tmp.name)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"No se pudo leer el Excel: {exc}")
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass
    if not specs:
        raise HTTPException(status_code=400, detail="No se encontraron bloques 'Codigo Tabla:' en el Excel.")
    res = save_specs(specs, file.filename)
    res["with_mapping"] = sum(1 for v in specs.values() if v.get("mapping"))
    res["kind"] = "especificacion"
    return res


@router.post("/csv-compare")
async def csv_compare(request: str = Form(...), file: Optional[UploadFile] = File(None)):
    """Compara el CSV que generaría el producto (completo, simulado) con una referencia:
    - el CSV que recibe el cliente (si se sube el archivo): manda en valores Y formato;
    - si no hay archivo, lo publicado en DB_DATA_CORE para el cubo del reporte: manda en valores, nombres y
      periodos; el formato queda en el estándar del cliente (DEFAULT_CSV_FORMAT).
    SOLO LECTURA: no inserta ni sube nada."""
    import json as _json
    import pandas as pd
    from core.client_csv_compare import read_client_file, compare_with_client, build_corrections

    try:
        req = CsvPreviewRequest(**_json.loads(request))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Solicitud inválida: {exc}")

    reference_info: Dict[str, Any] = {}
    if file is not None and file.filename:
        content = await file.read()
        if len(content) > 50 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="La muestra de Analyze supera 50 MB.")
        try:
            ref, notes = read_client_file(content, file.filename)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"No se pudo leer la muestra de Analyze (CSV o Excel): {exc}")
        reference, reference_info = "cliente", {"file": file.filename, "notes": notes}
    else:
        ref, reference_info = _core_reference(req.reports)
        reference = "db_data_core"

    prev = _csv_preview(req, 2_000_000)
    product_sample = prev.pop("_product_sample", None)
    plus = (prev.get("preview") or {}).get("plus") or {}
    if not plus.get("ok"):
        raise HTTPException(status_code=400, detail=f"La vista previa del producto falló: {plus.get('error') or 'sin datos'}")
    ours = pd.DataFrame(plus["rows"], columns=plus["columns"])
    result = compare_with_client(ours, ref, reference=reference)
    # Claves repetidas en la tabla del producto: el MERGE de Python falla o duplica filas y DBT las SUMA
    mc = (prev.get("preview") or {}).get("merge_check") or {}
    if mc.get("checked") and not mc.get("ok"):
        result["summary"].insert(0, (
            f"Claves repetidas en la tabla del producto: {mc.get('duplicate_groups')} combinaciones de "
            f"{', '.join(mc.get('key_columns') or [])} aparecen más de una vez. Vienen de la migración (filas "
            f"cargadas dos veces) o falta una dimensión. En Python el MERGE las duplica o falla y en DBT se SUMAN: "
            f"hay que corregirlo en la migración o agregar la dimensión que las distingue."))
    result["merge_check"] = mc

    # encabezado del CSV -> columna del producto (para escribir las reglas sobre la columna real)
    header_to_col = {}
    for c in req.business_columns:
        name = (c.name or "").strip()
        if name:
            header_to_col[req.aliases.get(name) or presentation_name(name)] = name
    corr = build_corrections(result, header_to_col)
    if reference == "cliente":
        _add_currency_corrections(corr, ref, result, header_to_col, req)
    _add_pivot_correction(corr, ref, result, header_to_col, req, product_sample)
    _assign_reports(corr, req)
    result["corrections"] = corr
    result["csv_sql"] = prev.get("csv_sql")
    result["mode"] = (prev.get("preview") or {}).get("mode")
    result["reference_info"] = reference_info
    result["client_file"] = reference_info.get("file")
    result["read_only"] = True
    return result


def _simulate_merge(df, biz):
    """Varios reportes en un producto: Product_Base.load_to_database hace MERGE por las columnas no numéricas,
    así que las filas de _01 y _02 con la misma clave (tiempo + dimensiones) quedan en UNA fila con los hechos de
    ambos (DBT hace lo mismo con GROUP BY). Filas con una clave vacía no empatan en el MERGE (NULL <> NULL)."""
    import pandas as pd
    numeric = {c["name"] for c in biz if any(t in (c.get("type") or "").lower()
                                             for t in ("numeric", "int", "float", "double", "decimal", "real"))}
    keys = [c for c in df.columns if c not in numeric and c not in ("robot", "id")]
    if not keys:
        return df
    null_key = df[keys].isna().any(axis=1)
    facts = [c for c in df.columns if c in numeric]
    agg = {c: (lambda s: s.dropna().iloc[-1] if s.notna().any() else pd.NA) for c in facts}
    agg["robot"] = lambda s: ";".join(dict.fromkeys(s.astype(str)))
    merged = df[~null_key].groupby(keys, sort=False, dropna=False).agg(agg).reset_index()
    out = pd.concat([merged, df[null_key]], ignore_index=True)
    return out[list(df.columns)]


def _add_pivot_correction(corr, ref, result, header_to_col, req, sample) -> None:
    """Hechos que Analyze publica como COLUMNAS y que en la migración son filas (una columna de hecho + una
    dimensión que dice cuál es, ej. Tipo de Operación). Se propone el pivot (T2)."""
    from core.client_csv_compare import detect_pivot, pivot_rule, _plain
    from core.published_compare import _ident
    if sample is None or getattr(sample, "empty", True):
        return
    numeric = [c.name for c in req.business_columns
               if any(t in (c.type or "").lower() for t in ("numeric", "int", "float", "double", "decimal", "real"))]
    try:
        pv = detect_pivot(sample, ref, result["columns"]["missing"], header_to_col, numeric)
    except Exception:
        pv = None
    if not pv:
        return
    order = {h: i for i, h in enumerate(ref.columns)}  # mismo orden de columnas que la referencia
    pv["columns"] = dict(sorted(pv["columns"].items(), key=lambda kv: order.get(kv[0], 999)))
    names = {h: _ident(h) for h in pv["columns"]}
    many = pv.get("rows_per_period", 1) > 1.05
    dims_txt = " + ".join(pv["dims"])
    corr["rules"].append({
        "id": "pivot", "kind": "clean",
        "label": (f"Pasar {dims_txt} a columnas (pivot T2): "
                  + "; ".join(f"{'/'.join(str(x) for x in v.values())} → '{h}'" for h, v in pv["columns"].items())
                  + f". Valores de '{pv['fact']}'; coincide en {pv['match']:.1%} de {pv['checked']} periodos."
                  + (f" Hay ~{pv['rows_per_period']} filas por periodo: se toma la ÚLTIMA cargada (sin columna de hora "
                     f"el orden no es seguro; DBT usa MAX)." if many else "")),
        "code": pivot_rule(pv, names),
        "add_columns": [{"name": names[h], "type": "numeric"} for h in pv["columns"]],
        "remove_columns": list(pv["dims"]) + [pv["fact"]],
    })
    for h in pv["columns"]:
        corr["aliases"][names[h]] = h
    done = {f"'{h}'" for h in pv["columns"]}
    corr["pending"] = [p for p in corr["pending"] if not any(d in p for d in done)]


def _rule_needs(rule: Dict[str, Any]) -> set:
    """Columnas que la regla necesita en el reporte (las que lee, no las que crea)."""
    if rule.get("kind") == "currency":
        return {rule["currency"]["amount_col"]}
    code = rule.get("code") or ""
    mp = re.match(r"^_d = (\[.*?\]); _v = '(\w+)';", code)
    if mp:  # pivot: dimensiones + hecho
        import ast
        return set(ast.literal_eval(mp.group(1))) | {mp.group(2)}
    m = re.match(r"^_f = (\[.*?\]);.*\[\['(\w+)'\]\]", code)
    if m:  # grilla completa: hechos + tiempo
        import ast
        return set(ast.literal_eval(m.group(1))) | {m.group(2)}
    lhs = re.match(r"^dataframe\['(\w+)'\] = ", code)
    read = set(re.findall(r"dataframe\['(\w+)'\]", code))
    if lhs and code.count(f"dataframe['{lhs.group(1)}']") == 1:
        read.discard(lhs.group(1))  # columna nueva (ej. orden_<dim>)
    return read


def _assign_reports(corr: Dict[str, Any], req: CsvPreviewRequest) -> None:
    """Producto con varios reportes (_01, _02...): cada corrección va a los reportes que tienen las columnas que
    usa. Si se pusiera en un reporte sin esa columna, el robot Python fallaría (KeyError) y el modelo DBT no
    compilaría. Renombrar un valor que un reporte no tiene no le afecta, así que se aplica a todos los que tienen
    la columna."""
    rep_cols: Dict[str, set] = {}
    for rep in req.reports:
        cols = {sanitize_identifier(d) for s_, d in (req.select_mappings.get(rep) or {}).items() if s_ and d}
        for r in (req.clean_rules or {}).get(rep) or []:
            m = re.match(r"^dataframe\['(\w+)'\] = ", r)
            if m:
                cols.add(m.group(1))
        rep_cols[rep] = cols
    created: Dict[str, set] = {rep: set() for rep in req.reports}
    for rule in corr.get("rules", []):
        needs = _rule_needs(rule)
        reps = [rep for rep in req.reports if needs <= (rep_cols[rep] | created[rep])]
        rule["reports"] = reps
        for nc in [rule.get("add_column") or {}] + list(rule.get("add_columns") or []):
            if nc.get("name"):
                for rep in reps:
                    created[rep].add(nc["name"])
        if not reps:
            rule["label"] += f" (ningún reporte tiene la columna: {', '.join(sorted(needs))})"
        elif len(req.reports) > 1 and len(reps) < len(req.reports):
            rule["label"] += f" (solo en {', '.join(reps)})"


def _add_currency_corrections(corr, ref, result, header_to_col, req) -> None:
    """Columna faltante que es otra convertida con el TC del BCB (ej. Base US$): se propone como columna REAL del
    producto (estructura) calculada con CurrencyExchange; en la vista previa se usa el TC de DB_DATA_CORE."""
    from core.client_csv_compare import detect_currency_columns, _plain
    from core.published_compare import core_engine_from, historic_usd_rate
    try:
        fx = historic_usd_rate(core_engine_from(get_engine()))
    except Exception:
        fx = None
    for d in detect_currency_columns(ref, result["columns"]["missing"], header_to_col, fx, req.data_frequency):
        conv = currency_column_names({"valor": d["amount_col"]}, d["to"])["converted_col"]
        extra = (f" {d['without_rate']} filas de la muestra son anteriores al TC publicado en DB_DATA_CORE: en la vista "
                 f"previa quedan vacías." if d["without_rate"] else "")
        corr["rules"].append({
            "id": f"fx_{conv}", "kind": "currency",
            "label": (f"Nueva columna {conv} ('{d['header']}') = {d['source_header']} "
                      f"{'÷' if d['from'] == 'BOB' else '×'} tipo de cambio de compra del BCB del último día del periodo "
                      f"(coincide en {d['match']:.1%} de {d['checked']} filas).{extra}"),
            "code": (f"CurrencyExchange {d['from']} -> {d['to']}: {d['amount_col']} -> {conv} "
                     f"(fecha = último día del periodo)"),
            "add_column": {"name": conv, "type": "numeric"},
            "currency": {"from": d["from"], "to": d["to"], "amount_col": d["amount_col"], "converted_col": conv,
                         "date_col": "tiempo"},
        })
        corr["aliases"][conv] = d["header"]
        corr["pending"] = [p for p in corr["pending"] if f"'{d['header']}'" not in p or not p.startswith("Falta la columna")]


def _core_reference(reports: List[str]):
    """Dataset de DB_DATA_CORE (raw.d_<id>) del cubo de los reportes, completo y como texto. Solo lectura."""
    import pandas as pd
    from sqlalchemy import text
    from core.published_compare import core_engine_from, report_targets, published_dataset, _q

    plat = get_engine()
    core = core_engine_from(plat)
    if plat is None or core is None:
        raise HTTPException(status_code=400, detail="Sin conexión a platform_db / DB_DATA_CORE: sube el CSV del cliente para comparar.")
    try:
        for rep in reports:
            cubes, _table = report_targets(plat, rep)
            for cube in cubes:
                ds = published_dataset(core, cube)
                if not ds:
                    continue
                with core.connect() as c:
                    df = pd.read_sql_query(text(f"SELECT * FROM raw.{_q(ds['table'][1])}"), c)
                df = df.astype(object).where(df.notna(), "").astype(str)
                return df, {"cube": ds["cube"], "dataset_id": ds["dataset_id"], "name": ds["name"], "rows": len(df)}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"No se pudo leer DB_DATA_CORE: {type(exc).__name__}: {str(exc)[:160]}")
    raise HTTPException(status_code=404, detail="Ningún cubo de estos reportes está en DB_DATA_CORE: sube el CSV del cliente para comparar.")
