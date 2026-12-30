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
    # Cruces con tablas auxiliares (data_aux_prod). Solo en los robots que los necesitan.
    enrichments: List[Dict[str, Any]] = Field(default_factory=list)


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
        # Las columnas que agrega una tabla auxiliar deben existir en la tabla del producto (texto)
        existing = {c.get("name", "").strip().lower() for c in biz_cols}
        for e in req.enrichments or []:
            for dst in (e.get("columns") or {}).values():
                if dst and dst.strip().lower() not in existing:
                    biz_cols.append({"name": dst.strip(), "type": "text"})
                    existing.add(dst.strip().lower())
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
                enrichments=req.enrichments,
            )
    elif ptype == "dbt":
        sources = resolve_report_sources(get_engine(), reports)
        schema_yml_snippet = generate_dbt_schema_snippet(code, reports, product_type="dbt", report_sources=sources,
                                                         aux_tables=[e["table"] for e in req.enrichments if e.get("table")])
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
            enrichments=req.enrichments,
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
    # Cruces con tablas auxiliares de prueba (core/aux_tables.py): agregan columnas que la migración no trae
    enrichments: List[Dict[str, Any]] = Field(default_factory=list)
    limit: int = 50


@router.post("/csv-preview")
def csv_preview(req: CsvPreviewRequest):
    """Genera/valida el csv_sql y muestra el resultado plus/free. SOLO LECTURA: no inserta ni sube nada."""
    out = _csv_preview(req, max(1, min(int(req.limit or 50), 500)))
    out.pop("_product_sample", None)
    return out


def _csv_preview(req: CsvPreviewRequest, limit: int, date_range=None):
    import pandas as pd

    code = _validate_product_code(req.product_code)
    cfg = get_current_config()
    biz = [c.model_dump() for c in req.business_columns]
    # Las columnas que agrega una tabla auxiliar son columnas del producto (texto) aunque no estén en la estructura
    known = {c["name"] for c in biz}
    for e in req.enrichments or []:
        for dst in (e.get("columns") or {}).values():
            if dst and dst not in known:
                biz.append({"name": dst, "type": "text"})
                known.add(dst)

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
    enrichment_info: Dict[str, Any] = {}
    aux_cache: Dict[str, Any] = {}
    if preview is None:
        # La tabla del producto aún no existe: se arma con la muestra de cada reporte + sus reglas
        frames = []
        for rep in req.reports:
            # Comparación (limit grande): tabla completa; vista previa normal: muestra de 2000 filas
            df_rep, src = load_report_sample(rep, plat_engine, data_engine, cfg.get("new_repo", ""), cfg.get("old_repo", ""),
                                             max_rows=None if limit >= 100_000 else 2000, date_range=date_range)
            sources[rep] = src
            if df_rep is None or df_rep.empty:
                continue
            from core.aux_tables import split_rules
            clean_pre, clean_post = split_rules((req.clean_rules or {}).get(rep), req.enrichments)
            filt_pre, filt_post = split_rules((req.filter_rules or {}).get(rep), req.enrichments)
            df_t, _err = apply_product_rules(df_rep, req.select_mappings.get(rep) or {}, clean_pre, filt_pre)
            if req.enrichments:
                # Solo sobre la copia del producto: la migración no se toca
                from core.aux_tables import apply_enrichments
                df_t, enrichment_info[rep] = apply_enrichments(df_t, req.enrichments, aux_cache, engine=data_engine)
                if clean_post or filt_post:  # reglas sobre columnas del catálogo: después del cruce
                    df_t, _err2 = apply_product_rules(df_t, {}, clean_post, filt_post)
                    _err = _err or _err2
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
        if enrichment_info:
            preview["enrichment"] = enrichment_info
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


# ---------------------------------------------------------------------------
# Tablas auxiliares de prueba (output/aux_tables/aux.sqlite, local): catálogos para enriquecer el producto
# ---------------------------------------------------------------------------

def _aux_engine(country: str = "BO"):
    """DATA_DB_<PAÍS> (esquema data_aux_prod) si hay conexión; si no, None = SQLite local de respaldo."""
    country = (country or "BO").strip().upper()
    if not re.match(r"^[A-Z]{2}$", country):
        raise HTTPException(status_code=400, detail="País inválido (ej. BO).")
    engine = get_data_engine(country=country)
    try:
        from sqlalchemy import text as _text
        with engine.connect() as conn:
            conn.execute(_text("SELECT 1"))
        return engine
    except Exception:
        return None


@router.get("/aux-tables")
def list_aux_tables(country: str = "BO"):
    from core.aux_tables import list_tables, AUX_SCHEMA, AUX_DB
    engine = _aux_engine(country)
    try:
        tables = list_tables(engine)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"No se pudieron listar: {type(exc).__name__}: {str(exc)[:200]}")
    return {"tables": tables, "location": f"DATA_DB_{country.upper()}.{AUX_SCHEMA}" if engine is not None
            else f"local ({AUX_DB}): sin conexión a DATA_DB_{country.upper()}"}


@router.post("/aux-tables/inspect")
async def inspect_aux_file(file: UploadFile = File(...), sheet: str = Form("")):
    """Columnas del archivo (Excel/CSV) antes de importarlo, para elegir cuáles no guardar."""
    from starlette.concurrency import run_in_threadpool
    from core.aux_tables import preview_columns
    content = await file.read()
    try:
        return await run_in_threadpool(preview_columns, content, file.filename or "", sheet or None)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"No se pudo leer el archivo: {exc}")


@router.post("/aux-tables/import")
async def import_aux_table(file: UploadFile = File(...), name: str = Form(...), sheet: str = Form(""),
                           exclude: str = Form("[]"), country: str = Form("BO")):
    """Guarda el archivo como tabla auxiliar de prueba en DATA_DB_<PAÍS>.data_aux_prod (reemplaza si existe; sin
    conexión, en la SQLite local). Solo escribe la tabla aux_<nombre> y su registro: no toca la migración."""
    import json as _json
    from starlette.concurrency import run_in_threadpool
    from core.aux_tables import import_table
    content = await file.read()
    if len(content) > 100 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="El archivo supera 100 MB.")
    try:
        excl = _json.loads(exclude or "[]")
        engine = await run_in_threadpool(_aux_engine, country)
        return await run_in_threadpool(import_table, content, file.filename or "", name, sheet or None, excl, engine)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"No se pudo importar: {exc}")


class SuggestEnrichmentRequest(CsvPreviewRequest):
    have_headers: List[str] = Field(default_factory=list)  # columnas de la referencia ya resueltas
    skip_tables: List[str] = Field(default_factory=list)
    aux_table: str = ""
    reference: Optional[Dict[str, Any]] = None  # {db_id, table}: el producto a lograr


@router.post("/aux-tables/suggest")
async def suggest_aux_enrichment(req: SuggestEnrichmentRequest):
    """Configura solo el cruce con la tabla auxiliar (solo lectura): clave, columnas, nombres y equivalencias."""
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(_suggest_aux_enrichment, req)


def _suggest_aux_enrichment(req: SuggestEnrichmentRequest):
    from core.aux_tables import list_tables, read_table, suggest_enrichment
    import pandas as pd
    code = _validate_product_code(req.product_code)
    cfg = get_current_config()
    country = extract_country_from_product_code(code)
    data_engine = get_data_engine(country=country)
    aux_engine = _aux_engine(country)
    tables = [t["name"] for t in list_tables(aux_engine)]
    if not tables:
        raise HTTPException(status_code=400, detail="No hay tablas auxiliares. Importa primero el Excel.")
    # Muestra del producto sin cruces (solo lectura)
    frames = []
    for rep in req.reports:
        df_rep, _src = load_report_sample(rep, get_engine(), data_engine, cfg.get("new_repo", ""), cfg.get("old_repo", ""),
                                          max_rows=200000)
        if df_rep is None or df_rep.empty:
            continue
        df_t, _err = apply_product_rules(df_rep, req.select_mappings.get(rep) or {}, (req.clean_rules or {}).get(rep),
                                         (req.filter_rules or {}).get(rep))
        frames.append(df_t)
    if not frames:
        raise HTTPException(status_code=400, detail="No hay datos de la migración para los reportes elegidos.")
    product = pd.concat(frames, ignore_index=True)
    ref = None
    if req.reference and req.reference.get("db_id") and req.reference.get("table"):
        from core import reference_db
        try:
            ref, _info = reference_db.read_sample(req.reference["db_id"], req.reference["table"], max_rows=50000)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"No se pudo leer la referencia: {exc}")
    headers = [req.aliases.get(c, c) for c in product.columns] + list(product.columns) + req.have_headers
    candidates = [req.aux_table] if req.aux_table else [t for t in tables if t not in req.skip_tables]
    if not candidates:
        return {"ok": False, "error": "No quedan tablas auxiliares por revisar.", "columns": {}}
    if req.aux_table and req.aux_table not in tables:
        raise HTTPException(status_code=404, detail=f"No existe la tabla auxiliar '{req.aux_table}'.")
    best = None
    for t in candidates:
        res = suggest_enrichment(product, read_table(t, engine=aux_engine), ref, headers, table=t)
        rank = (res.get("ok", False), len(res.get("columns") or {}), res.get("agreement") or 0, res.get("key_match") or 0)
        if best is None or rank > best[0]:
            best = (rank, res)
    return best[1]


@router.get("/aux-tables/{name}")
def preview_aux_table(name: str, limit: int = 100, country: str = "BO"):
    from core.aux_tables import read_table
    try:
        df = read_table(name, limit=max(1, min(int(limit or 100), 1000)), engine=_aux_engine(country))
    except (ValueError, KeyError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"name": name, "columns": list(df.columns), "rows": df.to_dict(orient="records")}


@router.post("/reference-db")
async def upload_reference_db(file: UploadFile = File(...), product_code: str = Form("")):
    """Sube la base SQLite con el producto que debemos lograr. Se guarda en output/reference_db/ y se lee
    siempre en modo solo lectura. Devuelve sus tablas y la que corresponde al producto (si se reconoce)."""
    from core.reference_db import save_reference_db, suggest_table
    content = await file.read()
    if len(content) > 500 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="La base SQLite supera 500 MB.")
    try:
        out = save_reference_db(content, file.filename or "")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"No se pudo leer la base SQLite: {exc}")
    if not out["tables"]:
        raise HTTPException(status_code=400, detail="La base SQLite no tiene tablas.")
    out["suggested_table"] = suggest_table(out["tables"], product_code)
    return out


class ConnectReferenceDbRequest(BaseModel):
    path: str
    product_code: str = ""


@router.post("/reference-db/connect")
def connect_reference_db(req: ConnectReferenceDbRequest):
    """Conecta (solo lectura) una base SQLite que ya está en el disco del servidor, sin copiarla. Con Docker la
    ruta es la del contenedor: deja el archivo en ./output (montado en /app/output)."""
    from core.reference_db import connect_path, suggest_table
    try:
        out = connect_path(req.path)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"No se pudo conectar la base SQLite: {exc}")
    if not out["tables"]:
        raise HTTPException(status_code=400, detail="La base SQLite no tiene tablas.")
    out["suggested_table"] = suggest_table(out["tables"], req.product_code)
    return out


@router.get("/reference-db/current")
def current_reference_db(product_code: str = ""):
    """La última base de referencia conectada (para no conectarla otra vez al abrir la pantalla)."""
    from core.reference_db import current, suggest_table
    out = current()
    if not out:
        return {"connected": False}
    out["connected"] = not out.get("error")
    out["suggested_table"] = suggest_table(out["tables"], product_code)
    return out


class ConnectReferencePgRequest(BaseModel):
    host: str
    port: int = 5432
    database: str
    user: str
    password: str = ""  # vacía = REF_DB_PASS del .env. Nunca se guarda en disco.
    schema_name: str = ""
    product_code: str = ""


@router.post("/reference-db/connect-postgres")
def connect_reference_pg(req: ConnectReferencePgRequest):
    """Conecta (solo lectura) una base PostgreSQL con el producto final a lograr."""
    from core.reference_db import connect_postgres, suggest_table
    try:
        out = connect_postgres(req.host, req.port, req.database, req.user, req.password, req.schema_name)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not out["tables"]:
        raise HTTPException(status_code=400, detail="La base no tiene tablas visibles para ese usuario/esquema.")
    out["suggested_table"] = suggest_table(out["tables"], req.product_code)
    out["connected"] = True
    return out


class DistinctRequest(BaseModel):
    columns: List[str]
    limit: int = 20_000


@router.post("/reference-db/{db_id}/table/{table}/distinct")
def reference_distinct(db_id: str, table: str, req: DistinctRequest):
    """Combinaciones distintas de columnas de la tabla de referencia (solo lectura)."""
    from core.reference_db import distinct_values
    try:
        df = distinct_values(db_id, table, req.columns, req.limit)
    except (ValueError, KeyError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"No se pudo leer: {type(exc).__name__}: {str(exc)[:200]}")
    return {"columns": list(df.columns), "rows": df.to_dict(orient="records"), "count": int(len(df))}


@router.get("/reference-db/{db_id}/table/{table}")
def preview_reference_table(db_id: str, table: str, limit: int = 100, offset: int = 0):
    """Ver una tabla de la base de referencia (solo lectura): sus columnas con el tipo que tienen los datos y
    una página de filas."""
    from core.reference_db import read_table, column_profile, list_tables, count_rows
    try:
        info = next((t for t in list_tables(db_id) if t["name"] == table), None)
        n = max(1, min(int(limit or 100), 1000))
        page = read_table(db_id, table, limit=n, offset=offset, order_first=True)
        prof_sample = read_table(db_id, table, limit=5000)  # tipos y ejemplos sobre las primeras 5000 filas
        total = count_rows(db_id, table) if offset == 0 or not info else (info or {}).get("rows")
    except (ValueError, KeyError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"No se pudo leer la tabla: {type(exc).__name__}: {str(exc)[:200]}")
    profile = column_profile(prof_sample)
    declared = (info or {}).get("declared_types") or {}
    for p in profile:
        p["declared_type"] = declared.get(p["column"], "")
    return {"table": table, "columns": list(page.columns), "total_rows": total if total is not None else (info or {}).get("rows"),
            "offset": int(offset), "limit": n, "profile": profile, "rows": page.to_dict(orient="records")}


def _product_table_frame(req: "CsvPreviewRequest", prev: Dict[str, Any], sample, ref_cols: List[str], date_range=None):
    """Tabla del producto para comparar a nivel tabla: la real (database."<código>", solo lectura) si existe;
    si no, la simulada con la muestra de cada reporte y sus reglas."""
    import pandas as pd
    from sqlalchemy import text as _text
    code = _validate_product_code(req.product_code)
    source = "simulada (muestra de cada reporte + reglas)"
    df = sample if sample is not None else pd.DataFrame()
    if (prev.get("preview") or {}).get("mode") == "database":
        engine = get_data_engine(country=extract_country_from_product_code(code))
        with engine.connect() as conn:
            trans = conn.begin()
            try:
                conn.execute(_text("SET TRANSACTION READ ONLY"))
                if date_range:
                    df = pd.read_sql_query(_text(f'SELECT * FROM "database"."{code}" WHERE tiempo BETWEEN :a AND :b'),
                                           conn, params={"a": date_range[0], "b": date_range[1]})
                else:
                    df = pd.read_sql_query(_text(f'SELECT * FROM "database"."{code}"'), conn)
            finally:
                trans.rollback()
        source = f'database."{code}" (tabla real, solo lectura)'
    df = df.copy()
    # Columnas técnicas que la referencia no trae (robot, id) no cuentan como diferencia
    df = df[[c for c in df.columns if c not in ("robot", "id") or c in ref_cols]]
    return df, source


def _align_date_text(ours, ref) -> Optional[str]:
    """La fecha en SQLite es texto: se escribe la nuestra con el mismo formato que la referencia
    ('2024-01-31' o '2024-01-31 00:00:00') para que la comparación no marque un formato de almacenamiento."""
    import pandas as pd
    for col in ("tiempo", "fecha"):
        if col in ours.columns and col in ref.columns:
            sample = ref[col][ref[col].astype(str).str.strip() != ""].astype(str)
            if sample.empty:
                continue
            fmt = "%Y-%m-%d %H:%M:%S" if sample.str.contains(":").mean() > 0.5 else "%Y-%m-%d"
            ours[col] = pd.to_datetime(ours[col], errors="coerce").dt.strftime(fmt).fillna("")
            return f"La columna {col} de la referencia es texto con formato '{fmt}': la nuestra se escribió igual."
    return None


@router.post("/csv-compare")
async def csv_compare(request: str = Form(...), file: Optional[UploadFile] = File(None),
                      reference_db: Optional[str] = Form(None)):
    """Compara el producto que generamos con una referencia:
    - una tabla de la base SQLite de referencia (reference_db = {"db_id","table","level"}): el producto que
      debemos lograr. level 'csv' compara con el CSV plus, 'tabla' con la tabla del producto, 'auto' decide
      por los nombres de columna. Manda en valores Y formato;
    - el CSV que recibe el cliente (si se sube el archivo): manda en valores Y formato;
    - si no hay archivo, lo publicado en DB_DATA_CORE para el cubo del reporte: manda en valores, nombres y
      periodos; el formato queda en el estándar del cliente (DEFAULT_CSV_FORMAT).
    SOLO LECTURA: no inserta ni sube nada.
    El trabajo pesado corre en un hilo aparte: mientras compara, el resto de la app sigue respondiendo."""
    import json as _json
    from starlette.concurrency import run_in_threadpool

    try:
        req = CsvPreviewRequest(**_json.loads(request))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Solicitud inválida: {exc}")

    if reference_db:
        return await run_in_threadpool(_compare_with_reference_db, req, reference_db)

    content, filename = None, ""
    if file is not None and file.filename:
        content = await file.read()
        filename = file.filename
        if len(content) > 50 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="La muestra de Analyze supera 50 MB.")
    return await run_in_threadpool(_compare_with_file_or_core, req, content, filename)


def _compare_with_file_or_core(req: "CsvPreviewRequest", content: Optional[bytes], filename: str) -> Dict[str, Any]:
    import pandas as pd
    from core.client_csv_compare import read_client_file, compare_with_client, build_corrections

    reference_info: Dict[str, Any] = {}
    if content is not None:
        try:
            ref, notes = read_client_file(content, filename)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"No se pudo leer la muestra de Analyze (CSV o Excel): {exc}")
        reference, reference_info = "cliente", {"file": filename, "notes": notes}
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


def _compare_with_reference_db(req: "CsvPreviewRequest", reference_db: str) -> Dict[str, Any]:
    """Comparación contra una tabla de la base SQLite de referencia (el producto que debemos lograr)."""
    import json as _json
    import pandas as pd
    from core.client_csv_compare import compare_with_client, build_corrections
    import time as _time
    from core.reference_db import read_sample, db_filename, detect_level, DEFAULT_SAMPLE_ROWS

    timings: Dict[str, float] = {}
    t0 = _time.perf_counter()
    try:
        spec = _json.loads(reference_db)
        db_id, table = str(spec.get("db_id") or ""), str(spec.get("table") or "")
        level = str(spec.get("level") or "auto")
        max_rows = int(spec.get("max_rows") or DEFAULT_SAMPLE_ROWS)
        date_from, date_to = str(spec.get("date_from") or ""), str(spec.get("date_to") or "")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"reference_db inválido: {exc}")
    if not table:
        raise HTTPException(status_code=400, detail="Elige la tabla de la base de referencia.")
    max_rows = max(100, min(max_rows, 1_000_000))
    try:
        ref, sample_info = read_sample(db_id, table, max_rows, date_from, date_to)
    except (ValueError, KeyError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"No se pudo leer la base de referencia: {type(exc).__name__}: {str(exc)[:200]}")
    if ref.empty:
        raise HTTPException(status_code=400, detail=f"La tabla '{table}' de la base de referencia no tiene filas"
                                                    f"{' en ese rango de fechas' if date_from or date_to else ''}.")
    timings["referencia"] = _time.perf_counter() - t0

    # Encabezados: si nadie puso uno, el de la referencia tal cual (estacion_nombre -> 'Estación - Nombre')
    from core.aux_tables import snake_name
    by_snake = {snake_name(c): str(c) for c in ref.columns}
    auto_aliases = {c.name: by_snake[c.name] for c in req.business_columns
                    if c.name in by_snake and not (req.aliases.get(c.name) or "").strip()}
    req.aliases = {**req.aliases, **auto_aliases}

    # El producto se arma solo con los periodos de la muestra (+ 400 días antes, por reglas que miran periodos
    # anteriores, ej. variaciones). Las filas nuestras fuera de la muestra no cuentan en la comparación.
    span = sample_info.get("span")
    date_range = None
    if span:
        start = (pd.Timestamp(span[0]) - pd.Timedelta(days=400)).strftime("%Y-%m-%d")
        date_range = (start, span[1])
    t1 = _time.perf_counter()
    prev = _csv_preview(req, 2_000_000, date_range=date_range)
    timings["producto"] = _time.perf_counter() - t1
    product_sample = prev.pop("_product_sample", None)
    plus = (prev.get("preview") or {}).get("plus") or {}

    biz_names = [c.name for c in req.business_columns if (c.name or "").strip()]
    for e in req.enrichments or []:  # las columnas del catálogo también se comparan y corrigen
        biz_names += [d for d in (e.get("columns") or {}).values() if d and d not in biz_names]
    csv_headers = list(plus.get("columns") or []) or [req.aliases.get(n) or presentation_name(n) for n in biz_names]
    detected, hits = detect_level(list(ref.columns), csv_headers, biz_names + ["robot", "id"])
    if level not in ("csv", "tabla"):
        level = detected

    notes: List[str] = []
    if sample_info.get("truncated"):
        notes.append(f"La tabla de referencia tiene más filas que el tope: se tomaron las {sample_info['rows_read']:,} más "
                     f"recientes ({span[0]} a {span[1]}). Cambia el tope o el rango de fechas para revisar otro tramo."
                     if span else f"Se tomaron las primeras {sample_info['rows_read']:,} filas (la tabla no tiene columna de fecha).")
    if date_range:
        notes.append(f"Nuestro producto se armó solo con la migración de {date_range[0]} a {date_range[1]} "
                     f"(periodos de la muestra y 400 días antes, por reglas que miran periodos anteriores).")
    if level == "csv":
        if not plus.get("ok"):
            raise HTTPException(status_code=400, detail=f"La vista previa del producto falló: {plus.get('error') or 'sin datos'}")
        ours = pd.DataFrame(plus["rows"], columns=plus["columns"])
        header_to_col = {req.aliases.get(n) or presentation_name(n): n for n in biz_names}
        ours_source = f"CSV plus del producto ({(prev.get('preview') or {}).get('mode')})"
    else:
        try:
            ours, ours_source = _product_table_frame(req, prev, product_sample, list(ref.columns), date_range)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"No se pudo leer la tabla del producto: {type(exc).__name__}: {str(exc)[:160]}")
        if ours.empty:
            raise HTTPException(status_code=400, detail="La tabla del producto quedó vacía: revisa los reportes y sus reglas.")
        header_to_col = {n: n for n in biz_names}
        note = _align_date_text(ours, ref)
        if note:
            notes.append(note)

    # La tabla de la base es una MUESTRA del producto final: manda en columnas (nombre, orden, tipo) y en los
    # valores de las filas que trae; nuestras filas de más no son diferencia.
    from core.reference_db import compare_columns
    t2 = _time.perf_counter()
    result = compare_with_client(ours, ref, reference="cliente", sample=True)
    result["column_structure"] = compare_columns(ours, ref)
    p = result.get("periods") or {}
    if not p.get("only_client"):  # periodos que solo tenemos nosotros: normal en una muestra
        result["summary"] = [t for t in result["summary"] if not t.startswith("Periodos:")]
    cs = result["column_structure"]
    if not cs["identical"]:
        bad = [r for r in cs["columns"] if r["status"] != "ok"]
        result["summary"].insert(0, (
            f"Columnas: {cs['matched']} de {cs['ref_count']} iguales a la referencia"
            + (f"; con diferencias: {', '.join(r['column'] + ' (' + r['status'] + ')' for r in bad)}" if bad else "")
            + (f"; sobran: {', '.join(cs['extra'])}" if cs["extra"] else "") + "."))
    mc = (prev.get("preview") or {}).get("merge_check") or {}
    if mc.get("checked") and not mc.get("ok"):
        result["summary"].insert(0, (
            f"Claves repetidas en la tabla del producto: {mc.get('duplicate_groups')} combinaciones de "
            f"{', '.join(mc.get('key_columns') or [])} aparecen más de una vez (vienen de la migración o falta una dimensión)."))
    result["merge_check"] = mc

    corr = build_corrections(result, header_to_col)
    _add_currency_corrections(corr, ref, result, header_to_col, req)
    _add_pivot_correction(corr, ref, result, header_to_col, req, product_sample)
    _add_keep_filter(corr, result, header_to_col, ours, ref, db_id, table)
    _assign_reports(corr, req)
    corr["aliases"].update(auto_aliases)
    ref_plain = {str(c).strip().lower(): c for c in ref.columns}
    if level == "csv" and "tiempo" in biz_names and "fecha" in ref_plain and "tiempo" not in ref_plain:
        corr["aliases"]["tiempo"] = str(ref_plain["fecha"])  # la referencia llama Fecha a nuestra columna Tiempo
    if level == "tabla":
        corr["csv_options"] = None  # el formato del CSV no aplica a la tabla del producto
    result["corrections"] = corr
    result["reference"] = "sqlite"
    result["csv_sql"] = prev.get("csv_sql")
    result["mode"] = (prev.get("preview") or {}).get("mode")
    result["reference_info"] = {
        "db_id": db_id, "file": db_filename(db_id), "table": table, "rows": int(len(ref)),
        "level": level, "detected_level": detected, "column_hits": hits, "ours_source": ours_source, "notes": notes,
        "sample": True, "our_rows": int(len(ours)),
        "sample_info": sample_info, "product_range": list(date_range) if date_range else None,
        "sources": (prev.get("preview") or {}).get("sources"),
        "enrichment": (prev.get("preview") or {}).get("enrichment"),
    }
    timings["comparación"] = _time.perf_counter() - t2
    result["reference_info"]["timings"] = {k: round(v, 1) for k, v in timings.items()}
    result["client_file"] = f"{db_filename(db_id)} · {table}"
    result["read_only"] = True
    return result


class AutoBuildRequest(BaseModel):
    product_code: str
    product_name: str = ""
    reports: List[str]
    reference: Dict[str, str]  # {db_id, table}
    aux_table: str = ""  # "" = buscar entre todas; nombre = usar esa; "__none__" = no usar ninguna


@router.post("/auto-build")
def auto_build_product(req: AutoBuildRequest):
    """Arma la configuración completa del producto (mapeo, tabla auxiliar, reglas y formato) a partir de la
    migración y de la tabla de referencia, y lo compara con ella. SOLO LECTURA: no crea tablas ni guarda archivos."""
    import json as _json
    import pandas as pd
    from core.aux_tables import list_tables
    from core.migrator_product import detect_frequency
    from core.product_builder import suggest_mapping, explain_differences
    from core.reference_db import read_sample

    code = _validate_product_code(req.product_code)
    reports = [r.strip().upper() for r in req.reports if r.strip()]
    db_id, table = req.reference.get("db_id") or "", req.reference.get("table") or ""
    if not reports:
        raise HTTPException(status_code=400, detail="Agrega al menos un reporte de la migración.")
    if not (db_id and table):
        raise HTTPException(status_code=400, detail="Conecta la base de referencia y elige la tabla del producto a lograr.")
    cfg = get_current_config()
    country = extract_country_from_product_code(code)
    data_engine = get_data_engine(country=country)

    # 1. Migración y el tramo de la referencia que coincide con ella
    raws: Dict[str, Any] = {}
    for rep in reports:
        df, _src = load_report_sample(rep, get_engine(), data_engine, cfg.get("new_repo", ""), cfg.get("old_repo", ""), max_rows=None)
        if df is None or df.empty:
            raise HTTPException(status_code=400, detail=f"La migración de {rep} no tiene datos.")
        raws[rep] = df
    dates = pd.concat([pd.to_datetime(d["fecha"], errors="coerce") for d in raws.values() if "fecha" in d.columns] or [pd.Series(dtype="datetime64[ns]")]).dropna()
    if dates.empty:
        raise HTTPException(status_code=400, detail="La migración no tiene una columna 'fecha' con datos.")
    d_from, d_to = dates.min().strftime("%Y-%m-%d"), dates.max().strftime("%Y-%m-%d")
    try:
        ref, _info = read_sample(db_id, table, 50_000, d_from, d_to)
    except (ValueError, KeyError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"No se pudo leer la referencia: {type(exc).__name__}: {str(exc)[:200]}")
    if ref.empty:
        raise HTTPException(status_code=400, detail=f"'{table}' no tiene filas entre {d_from} y {d_to}, que es lo que hay en la migración.")

    # 2. Mapeo
    notes: List[str] = [f"Se usó el tramo que tienen ambas: desde {d_from} ({len(ref):,} filas de la referencia)."]
    mappings: Dict[str, Dict[str, str]] = {}
    headers: Dict[str, str] = {}
    types: Dict[str, str] = {}
    for rep, df in raws.items():
        m = suggest_mapping(df, ref)
        if not m["ok"]:
            raise HTTPException(status_code=400, detail=f"{rep}: {m['error']}")
        mappings[rep] = m["mapping"]
        headers.update(m["headers"])
        types.update(m["types"])
        notes += [(f"{rep}: " if len(reports) > 1 else "") + n for n in m["notes"]]
    body = CsvPreviewRequest(
        product_code=code, product_name=req.product_name, reports=reports, select_mappings=mappings,
        business_columns=[BusinessColumn(name=n, type=t) for n, t in types.items()], aliases=headers,
        data_frequency=detect_frequency(dates) or "mensual")

    # 3. Tabla auxiliar, solo si a la migración le faltan columnas
    covered = set(headers.values())
    time_names = {"fecha", "tiempo", "ano", "anio", "mes", "dia", "trimestre", "semestre", "semana"}
    from core.aux_tables import snake_name
    pending_cols = [c for c in ref.columns if str(c) not in covered and snake_name(c) not in time_names]
    suggestions: List[Dict[str, Any]] = []
    aux_names = [t["name"] for t in list_tables(_aux_engine(country))] if pending_cols and req.aux_table != "__none__" else []
    if not pending_cols:
        notes.append("La migración ya tiene todas las columnas: no hace falta tabla auxiliar.")
    base = body.model_dump()
    used_tables: List[str] = []
    # Puede hacer falta más de una (ej. estaciones y otro catálogo): se sigue mientras falten columnas
    while aux_names and len(used_tables) < 3 and any(str(c) not in covered for c in pending_cols):
        sug = _suggest_aux_enrichment(SuggestEnrichmentRequest(
            **base, reference={"db_id": db_id, "table": table}, aux_table=req.aux_table,
            have_headers=sorted(covered) if used_tables else [], skip_tables=used_tables))
        if not (sug.get("ok") and sug.get("columns")):
            break
        keys = ("table", "df_key", "aux_key", "columns", "aliases", "use_aux_name", "empty_value", "empty_values")
        body.enrichments.append({**{k: sug[k] for k in keys}, "headers": sug["headers"],
                                 "use_aux_name": sug["use_aux_name"] and not used_tables})
        for src, dst in sug["columns"].items():
            body.aliases[dst] = sug["headers"][src]
            body.business_columns.append(BusinessColumn(name=dst, type="text"))
        covered |= set(sug["headers"].values())
        notes.append(f"Tabla auxiliar {sug['table']}: aporta {len(sug['columns'])} columna(s), "
                     f"{sug['agreement']:.0%} de coincidencia con la referencia"
                     + (f" (se revisaron {len(aux_names) - len(used_tables)})." if not req.aux_table else " (elegida por ti)."))
        notes += [f"{sug['headers'][src]} ← {sug['table']}.{src}" for src in sug["columns"]]
        suggestions.append(sug)
        used_tables.append(sug["table"])
        if req.aux_table:
            break
    pending: List[str] = []
    if req.aux_table not in ("", "__none__") and not used_tables:
        pending.append(f"La tabla auxiliar {req.aux_table} no sirve para este producto: sus datos no coinciden con las columnas que faltan.")

    # 4. Comparar, aplicar las correcciones (la referencia manda) y volver a comparar
    spec = _json.dumps({"db_id": db_id, "table": table, "level": "csv", "date_from": d_from, "date_to": d_to})
    first = _compare_with_reference_db(body, spec)
    corr = first["corrections"]
    applied = []
    manual = False
    for r in corr["rules"]:
        if r["kind"] not in ("clean", "filter") or r.get("remove_columns"):
            manual = True
            pending.append(f"Revisar a mano: {r['label']}")  # cambia la forma de la tabla: lo decide la persona
            continue
        target = body.filter_rules if r["kind"] == "filter" else body.clean_rules
        for rep in r.get("reports") or []:
            target.setdefault(rep, []).append(r["code"])
        for c in [r.get("add_column")] + list(r.get("add_columns") or []):
            if c:
                body.business_columns.append(BusinessColumn(**c))
        applied.append({"id": r["id"], "kind": r["kind"], "label": r["label"]})
    body.aliases.update(corr.get("aliases") or {})
    if corr.get("csv_options"):
        body.csv_options = corr["csv_options"]
    # Mismas columnas que la referencia siempre: lo que nadie aporta se crea vacío, y se avisa
    empty_columns: List[str] = []
    have = {str(v).strip() for v in body.aliases.values()}
    names = {c.name for c in body.business_columns}
    dims = [str(headers[n]) for n, t in types.items() if t == "text" and n in headers]
    for c in pending_cols:
        name = snake_name(c)
        if str(c) in covered or str(c).strip() in have or name in names:
            continue
        numeric = pd.to_numeric(ref[c].dropna(), errors="coerce").notna().mean() > 0.95 if ref[c].notna().any() else False
        if numeric and manual:
            continue  # la resuelve la corrección pendiente (moneda o hechos en columnas)
        body.business_columns.append(BusinessColumn(name=name, type="numeric" if numeric else "text"))
        body.aliases[name] = str(c)
        empty_columns.append(str(c).strip())
        # ¿El ejemplo trae siempre el mismo dato para cada valor de una dimensión? Entonces es un catálogo
        by = next((d for d in dims if ref[d].nunique() > 1 and ref.groupby(d)[c].nunique(dropna=False).max() == 1), None)
        pending.append(f"'{str(c).strip()}' queda vacía: no está en la migración ni en una tabla auxiliar."
                       + (f" Depende solo de '{by}', así que se puede resolver con una tabla auxiliar." if by and not numeric else ""))
    final = _compare_with_reference_db(body, spec)
    opts = (final.get("corrections") or {}).get("csv_options")
    if empty_columns and opts and opts != body.csv_options:
        body.csv_options = opts
        final = _compare_with_reference_db(body, spec)

    # 5. Qué dato impide que cada fila sea idéntica
    prev = _csv_preview(body, 2_000_000)
    plus = prev["preview"].get("plus") or {}
    ours = pd.DataFrame(plus.get("rows") or [], columns=plus.get("columns") or [])
    attrs = [body.aliases.get(d, d) for e in body.enrichments for d in e["columns"].values()]
    fact = next((headers[n] for n, t in types.items() if t == "numeric" and n in headers), "")
    diff = explain_differences(ours, ref, attrs + empty_columns, fact) if not ours.empty else {}
    if diff:  # las columnas vacías ya se avisan en pending
        diff["items"] = [x for x in diff["items"] if x["column"] not in empty_columns]
    config = body.model_dump()
    config.pop("limit", None)
    return {"config": config, "suggestion": suggestions[0] if suggestions else None, "aux_used": used_tables,
            "empty_columns": empty_columns, "notes": notes, "applied": applied,
            "pending": pending + [x for x in corr.get("pending") or [] if not x.startswith("Falta la columna")], "comparison": final, "differences": diff,
            "date_from": d_from, "date_to": d_to, "product_rows": int(len(ours)),
            "sample": {"columns": plus.get("columns") or [], "rows": (plus.get("rows") or [])[:8]}, "read_only": True}


class SaveDatasetRequest(CsvPreviewRequest):
    table_name: str = ""  # vacío = código del producto
    overwrite: bool = False  # True solo después de que el usuario confirme reemplazar


@router.post("/save-dataset")
def save_product_dataset(req: SaveDatasetRequest):
    """Guarda las filas del producto (las mismas del CSV plus) en DATA_DB_<PAIS>.datasets. No toca la migración."""
    import pandas as pd
    from core.datasets import TableExists, save_dataset
    code = _validate_product_code(req.product_code)
    country = extract_country_from_product_code(code)
    plus = _csv_preview(req, 2_000_000)["preview"].get("plus") or {}
    if not plus.get("ok"):
        raise HTTPException(status_code=400, detail=f"No se pudo armar el producto: {plus.get('error') or 'sin datos'}")
    df = pd.DataFrame(plus["rows"], columns=plus["columns"])
    try:
        res = save_dataset(df, req.table_name or code, get_data_engine(country=country),
                           source=f"{code} desde {', '.join(req.reports)}", overwrite=req.overwrite)
    except TableExists as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"No se guardó nada: {type(exc).__name__}: {str(exc)[:200]}")
    return {**res, "database": f"DATA_DB_{country}"}


@router.post("/csv-download")
def csv_download(req: CsvPreviewRequest):
    """El CSV completo del producto, para revisarlo. Se arma en memoria: no se guarda ni se sube nada."""
    import io
    import pandas as pd
    from fastapi.responses import Response
    prev = _csv_preview(req, 2_000_000)["preview"]
    plus = prev.get("plus") or {}
    if not plus.get("ok"):
        raise HTTPException(status_code=400, detail=f"No se pudo armar el CSV: {plus.get('error') or 'sin datos'}")
    buf = io.StringIO()
    pd.DataFrame(plus["rows"], columns=plus["columns"]).to_csv(buf, index=False, sep=";")  # mismo separador que Product_Base.create_csv
    return Response(content=buf.getvalue().encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{_validate_product_code(req.product_code)}_plus.csv"'})


def _add_keep_filter(corr, result, header_to_col, ours, ref, db_id, table) -> None:
    """La referencia solo usa algunos valores de una dimensión (ej. 3 parámetros de humedad de 20): propone quedarse
    con esos. Se mira la tabla ENTERA, no la muestra. Queda desmarcado: quitar filas lo decide la persona."""
    from core.client_csv_compare import _plain
    from core.reference_db import distinct_values
    h2c = {_plain(h): c for h, c in header_to_col.items()}
    o_by = {_plain(c): c for c in ours.columns}
    for d in result.get("dimensions", []):
        col, oc = h2c.get(_plain(d["column"])), o_by.get(_plain(d["column"]))
        real = next((c for c in ref.columns if _plain(c) == _plain(d["column"])), None)
        maps = {a: v["to"] for a, v in d["suggested_map"].items()}
        n_ref = ref[real].nunique() if real is not None else 0
        # Pocos valores en la referencia y muchos más nuestros: es un tema del producto, no una muestra parcial
        if not (col and oc) or not 1 <= n_ref <= 12 or d["only_ours_count"] - len(maps) < max(5, 2 * n_ref):
            continue
        try:
            keep = sorted(str(v).strip() for v in distinct_values(db_id, table, [real])[real] if str(v).strip())
        except Exception:
            continue
        vals = ours[oc].astype(str).str.strip().replace(maps)
        drop = vals[~vals.isin(keep)]
        if len(keep) > 12 or drop.empty or len(drop) == len(vals):
            continue
        corr["rules"].append({"id": f"keep_{col}", "kind": "filter", "default": False,
            "label": f"{d['column']}: publicar solo {', '.join(keep)} (quita {len(drop):,} de {len(vals):,} filas: "
                     f"{', '.join(sorted(drop.unique())[:20])})",
            "code": f"dataframe = dataframe[dataframe['{col}'].isin({keep!r})]"})


def _simulate_merge(df, biz):
    """Varios reportes en un producto: Product_Base.load_to_database hace MERGE por las columnas no numéricas,
    así que las filas de _01 y _02 con la misma clave (tiempo + dimensiones) quedan en UNA fila con los hechos de
    ambos (DBT hace lo mismo con GROUP BY). Filas con una clave vacía no empatan en el MERGE (NULL <> NULL)."""
    import pandas as pd
    numeric = {c["name"] for c in biz if any(t in (c.get("type") or "").lower()
                                             for t in ("numeric", "int", "float", "double", "decimal", "real"))}
    # Una columna sin ningún dato (falta en la migración) no la trae el robot: no es parte de la clave
    keys = [c for c in df.columns if c not in numeric and c not in ("robot", "id") and df[c].notna().any()]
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
        for e in req.enrichments or []:  # columnas que agrega la tabla auxiliar
            if e.get("df_key") in cols:
                cols.update(d for d in (e.get("columns") or {}).values() if d)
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
