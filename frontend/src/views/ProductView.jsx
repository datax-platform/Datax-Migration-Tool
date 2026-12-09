import React, { useState, useEffect } from "react";
import {
  Layers,
  Code,
  Database,
  Save,
  Play,
  RefreshCw,
  Plus,
  Trash2,
  Copy,
  CheckCircle2,
  AlertTriangle,
  Sparkles,
  Server,
  FolderGit2,
  GitBranch,
  Star,
  FileCode2,
  ArrowRight,
  Search,
  Info,
  Wand2,
  Check,
} from "lucide-react";
import Editor from "@monaco-editor/react";
import { api } from "../services/api";
import { Badge } from "../components/ui/Badge";
import { TerminalLogs } from "../components/ui/TerminalLogs";
import { Toast } from "../components/ui/Toast";

const PRODUCT_TYPES = [
  {
    id: "python",
    title: "Producto Python",
    subtitle: "Transformación con DataFrames (Product_Base)",
    flow: "get_product_data → pre_load → load → post_load → update_database",
    artifacts: "<codigo>.sql + <reporte>.py + DAG",
  },
  {
    id: "dbt",
    title: "Producto DBT",
    subtitle: "Transformación incremental 100% SQL",
    flow: "get_product_data → load (DBT) → post_load",
    artifacts: "schema.yml + marts/<codigo>.sql + DAG",
  },
  {
    id: "star",
    title: "Producto Estrella",
    subtitle: "Híbrido: pre_load Python (stg + dims) + DBT",
    flow: "get_product_data → pre_load (stg) → load (DBT) → post_load",
    artifacts: "<reporte>.py (dims) + marts/<codigo>.sql + DAG",
  },
];

const SQL_TYPES = [
  "text",
  "numeric",
  "date",
  "integer",
  "bigint",
  "boolean",
  "timestamp",
  "character varying(255)",
];

export function ProductView({ externalLogs = [], onClearLogs }) {
  const [toast, setToast] = useState(null);

  // Mode: "new" (crear desde cero) | "existing" (cargar V2 o V1)
  const [flowMode, setFlowMode] = useState("new");
  const [existingSource, setExistingSource] = useState("v2");
  const [selectedExistingCode, setSelectedExistingCode] = useState("");

  // Workspace tab: "config" | "code" | "deploy"
  const [activeTab, setActiveTab] = useState("config");

  // Overview data from backend
  const [loadingOverview, setLoadingOverview] = useState(false);
  const [v2Products, setV2Products] = useState([]);
  const [v1Products, setV1Products] = useState([]);
  const [dbCatalog, setDbCatalog] = useState({ available: false, columns: [], products: [], error: null });
  const [availableReports, setAvailableReports] = useState([]);
  const [dimensions, setDimensions] = useState([]);
  const [mandatoryColumns, setMandatoryColumns] = useState([]);

  // Product definition form
  const [productCode, setProductCode] = useState("DB_BO_000062");
  const [productType, setProductType] = useState("python");
  const [selectedReports, setSelectedReports] = useState([]);
  const [reportSearch, setReportSearch] = useState("");
  const [manualReportInput, setManualReportInput] = useState("");
  const [activeMappingReport, setActiveMappingReport] = useState("");

  // Business columns for Python SQL skeleton & DBT
  const [businessColumns, setBusinessColumns] = useState([
    { name: "categoria", type: "text" },
    { name: "tiempo", type: "date" },
    { name: "valor", type: "numeric" },
  ]);

  // Select mappings per report: { [reportCode]: [{ src, dst }] }
  const [selectMappings, setSelectMappings] = useState({});
  const [inspectingReport, setInspectingReport] = useState(false);
  const [suggestingNames, setSuggestingNames] = useState(false);
  const [nameSuggestions, setNameSuggestions] = useState({});
  const [specCount, setSpecCount] = useState(0);
  const [dictInfo, setDictInfo] = useState(null);
  const [reportColumnSources, setReportColumnSources] = useState({});

  // Python options
  const [useCurrencyExchange, setUseCurrencyExchange] = useState(false);
  // Columna convertida con el TC del BCB para la vista previa CSV (ej. base_us = base_bs ÷ TC)
  const [csvCurrency, setCsvCurrency] = useState(null);
  const [currencyFrom, setCurrencyFrom] = useState("USD");
  const [currencyTo, setCurrencyTo] = useState("BOB");

  // Star model dimensions
  const [dims, setDims] = useState([
    { table_name: "dim_compania_seguro", table_col: "nombre", df_col: "entidad", replacesJson: "" },
  ]);

  // Generated / Loaded artifacts
  const [targetRepo, setTargetRepo] = useState("v1"); // "v1" (old_repo) o "v2" (new_repo)
  const [profileMeta, setProfileMeta] = useState({});
  const [showPreviewModal, setShowPreviewModal] = useState(false);
  const [sqlSkeleton, setSqlSkeleton] = useState("");
  const [reportScripts, setReportScripts] = useState({});
  const [dbtMartSql, setDbtMartSql] = useState("");
  const [schemaYmlSnippet, setSchemaYmlSnippet] = useState("");
  const [dagPy, setDagPy] = useState("");
  const [activeCodeTab, setActiveCodeTab] = useState("sql");
  const [activeCodeReport, setActiveCodeReport] = useState("");
  const [saveDagOption, setSaveDagOption] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [saving, setSaving] = useState(false);

  // DB catalog filter
  const [catalogSearch, setCatalogSearch] = useState("");

  // csv_sql (post_load): solo vista previa, nada se inserta ni se sube
  const [csvProductName, setCsvProductName] = useState("");
  const [csvFrequency, setCsvFrequency] = useState("mensual");
  const [csvIncludeTime, setCsvIncludeTime] = useState(true);
  const [csvAliases, setCsvAliases] = useState({});
  const [csvSqlText, setCsvSqlText] = useState("");
  const [csvSqlEdited, setCsvSqlEdited] = useState(false);
  const [csvResult, setCsvResult] = useState(null);
  const [csvLoading, setCsvLoading] = useState(false);
  const [csvPreviewKind, setCsvPreviewKind] = useState("plus");
  // Formato del CSV del cliente (mes con nombre, columna Tiempo, orden, orden de columnas)
  const [csvOptions, setCsvOptions] = useState({});
  // Comparación contra el CSV que recibe el cliente (exportado de Analyze)
  const [clientCsvFile, setClientCsvFile] = useState(null);
  const [clientCmp, setClientCmp] = useState(null);
  const [clientCmpLoading, setClientCmpLoading] = useState(false);
  const [clientFixSel, setClientFixSel] = useState({});

  // Airflow Trigger / SSH state
  const [sshHost, setSshHost] = useState("10.0.0.16");
  const [sshPort, setSshPort] = useState(22);
  const [sshUser, setSshUser] = useState("datax-pds");
  const [sshPass, setSshPass] = useState("");
  const [triggerDagId, setTriggerDagId] = useState("DB_BO_0000XX");
  const [triggerReportCode, setTriggerReportCode] = useState("");
  const [triggerFromDate, setTriggerFromDate] = useState("2025-01-01");
  const [triggering, setTriggering] = useState(false);
  const [triggerResult, setTriggerResult] = useState(null);
  const [localLogs, setLocalLogs] = useState([]);

  useEffect(() => {
    loadOverview();
    loadSshDefaults();
  }, []);

  useEffect(() => {
    if (productCode) {
      setTriggerDagId(productCode);
    }
  }, [productCode]);

  useEffect(() => {
    if (selectedReports.length > 0) {
      if (!selectedReports.includes(activeMappingReport)) {
        setActiveMappingReport(selectedReports[0]);
      }
      if (!triggerReportCode || !selectedReports.includes(triggerReportCode)) {
        setTriggerReportCode(selectedReports[0]);
      }
    } else {
      setActiveMappingReport("");
    }
  }, [selectedReports]);

  const loadOverview = async () => {
    setLoadingOverview(true);
    try {
      const res = await api.get("/product/overview");
      setV2Products(res.data.v2_products || []);
      setV1Products(res.data.v1_products || []);
      setDbCatalog(res.data.db_catalog || { available: false, columns: [], products: [], error: null });
      setAvailableReports(res.data.available_reports || []);
      setDimensions(res.data.dimensions || []);
      setMandatoryColumns(res.data.mandatory_columns || []);
    } catch (err) {
      console.error("Error loading product overview:", err);
      setToast({
        type: "error",
        title: "Error al cargar fase Producto",
        message: err.response?.data?.detail || err.message,
      });
    } finally {
      setLoadingOverview(false);
    }
  };

  const loadSshDefaults = async () => {
    try {
      const res = await api.get("/config");
      const cfg = res.data?.config || {};
      if (cfg.ssh_host) setSshHost(cfg.ssh_host);
      if (cfg.ssh_port) setSshPort(cfg.ssh_port);
      if (cfg.ssh_user) setSshUser(cfg.ssh_user);
      if (cfg.ssh_pass) setSshPass(cfg.ssh_pass);
    } catch (e) {
      console.error("Error loading SSH config:", e);
    }
  };

  const handleLoadExistingProduct = async (codeToLoad = selectedExistingCode, source = existingSource) => {
    if (!codeToLoad) return;
    setGenerating(true);
    try {
      const res = await api.get(
        `/product/load?product_code=${encodeURIComponent(codeToLoad)}&source=${encodeURIComponent(source)}`
      );
      const d = res.data;
      setProductCode(d.product_code);
      setProductType(d.product_type || "python");
      setSelectedReports(d.reports || []);
      setSqlSkeleton(d.sql_skeleton || "");
      setReportScripts(d.report_scripts || {});
      setDbtMartSql(d.dbt_mart_sql || "");
      setSchemaYmlSnippet(d.schema_yml_snippet || "");
      setDagPy(d.dag_py || "");

      const repKeys = Object.keys(d.report_scripts || {});
      if (repKeys.length > 0) setActiveCodeReport(repKeys[0]);
      setActiveCodeTab(d.product_type === "dbt" ? "dbt" : d.product_type === "star" ? "py" : "sql");
      setActiveTab("code");
      setToast({
        type: "success",
        title: `Producto ${d.product_code} cargado (${source.toUpperCase()})`,
        message: `Tipo detectado: ${(d.product_type || "python").toUpperCase()}. Puedes editar y guardar en V2.`,
      });
    } catch (err) {
      setToast({
        type: "error",
        title: "No se pudo cargar el producto",
        message: err.response?.data?.detail || err.message,
      });
    } finally {
      setGenerating(false);
    }
  };

  const addReport = (code) => {
    const clean = (code || "").trim().toUpperCase();
    if (!clean) return;
    if (!selectedReports.includes(clean)) {
      setSelectedReports((prev) => [...prev, clean]);
      setSelectMappings((prev) => ({
        ...prev,
        [clean]: prev[clean] || [
          { src: "nv1", dst: "categoria" },
          { src: "fecha", dst: "tiempo" },
          { src: "valor", dst: "valor" },
        ],
      }));
    }
    setManualReportInput("");
  };

  const removeReport = (code) => {
    setSelectedReports((prev) => prev.filter((r) => r !== code));
  };

  const inspectReportColumns = async (reportCode) => {
    if (!reportCode) return;
    setInspectingReport(true);
    try {
      let res;
      let usedProfiler = false;
      try {
        res = await api.get(`/product/profile-report/${encodeURIComponent(reportCode)}`);
        usedProfiler = Boolean(res.data && res.data.success && res.data.pairs?.length > 0);
      } catch (e) {
        res = await api.get(`/product/report-columns/${encodeURIComponent(reportCode)}`);
      }

      if (usedProfiler) {
        const pairs = res.data.pairs || [];
        const sourceLabel = res.data.source || "perfilador";
        setReportColumnSources((prev) => ({ ...prev, [reportCode]: sourceLabel }));
        setSelectMappings((prev) => ({ ...prev, [reportCode]: pairs }));

        // Auto-sincronizar columnas de negocio inferidas
        if (res.data.business_columns?.length > 0) {
          setBusinessColumns(res.data.business_columns.map((c) => ({ name: c.name, type: c.type || "text" })));
        }

        setProfileMeta((prev) => ({
          ...prev,
          [reportCode]: {
            detected_scale: res.data.detected_scale,
            scale_factor: res.data.scale_factor,
            filter_rules: res.data.filter_rules,
            clean_rules: res.data.clean_rules,
            preview_rows: res.data.preview_rows,
            duplicate_check: res.data.duplicate_check,
            detected_totals: res.data.detected_totals,
            total_group_labels: res.data.total_group_labels,
            rules_error: res.data.rules_error,
          },
        }));

        setToast({
          type: "success",
          title: `Reporte perfilado con IA/Heurística (${reportCode})`,
          message: `${pairs.length} columnas inferidas desde ${sourceLabel}. Escala detectada: ${res.data.detected_scale || "Estándar"}.`,
        });
      } else {
        const cols = res.data.columns || [];
        const sourceLabel = res.data.source || "unknown";
        setReportColumnSources((prev) => ({ ...prev, [reportCode]: sourceLabel }));

        const existingPairs = selectMappings[reportCode] || [];
        const existingMap = new Map(existingPairs.map((p) => [p.src, p.dst]));

        const ignored = new Set(["id", "robot", "fecha_creacion", "fecha_modificacion", "observations"]);
        const pairs = cols
          .filter((c) => !ignored.has(c.name))
          .map((c) => {
            const prevDst = existingMap.get(c.name);
            let dst = "";
            if (prevDst && !prevDst.match(/^(nv\d+|titulo\d+)$/i)) {
              dst = prevDst;
            } else if (c.name === "fecha") {
              dst = "tiempo";
            } else if (c.name === "valor") {
              dst = "valor";
            } else if (c.name === "metrica" || c.name === "unidad_metrica") {
              dst = c.name;
            } else {
              dst = "";
            }
            return {
              src: c.name,
              dst: dst,
            };
          });

        if (pairs.length > 0) {
          setSelectMappings((prev) => ({ ...prev, [reportCode]: pairs }));
          setToast({
            type: "success",
            title: `Columnas detectadas (${reportCode})`,
            message: `${pairs.length} columnas cargadas desde ${sourceLabel}. Asigna nombres analíticos a las columnas vacías.`,
          });
        }
      }
    } catch (err) {
      setToast({
        type: "error",
        title: "Error al inspeccionar columnas",
        message: err.response?.data?.detail || err.message,
      });
    } finally {
      setInspectingReport(false);
    }
  };

  const updateMappingRow = (rep, idx, field, value) => {
    setSelectMappings((prev) => {
      const rows = [...(prev[rep] || [])];
      rows[idx] = { ...rows[idx], [field]: value };
      return { ...prev, [rep]: rows };
    });
  };

  const addMappingRow = (rep) => {
    setSelectMappings((prev) => ({
      ...prev,
      [rep]: [...(prev[rep] || []), { src: "", dst: "" }],
    }));
  };

  const removeMappingRow = (rep, idx) => {
    setSelectMappings((prev) => ({
      ...prev,
      [rep]: (prev[rep] || []).filter((_, i) => i !== idx),
    }));
  };

  const loadSpecCount = async () => {
    try {
      const res = await api.get("/product/specs");
      setSpecCount(res.data.count || 0);
      setDictInfo(res.data.dictionary || null);
    } catch {
      setSpecCount(0);
      setDictInfo(null);
    }
  };

  useEffect(() => {
    loadSpecCount();
  }, []);

  const handleImportSpecs = async (file) => {
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    try {
      const res = await api.post("/product/specs/import", form, { headers: { "Content-Type": "multipart/form-data" } });
      if (res.data.kind === "diccionario") {
        loadSpecCount();
        setToast({
          type: "success",
          title: "Diccionario de transformaciones importado",
          message: `${res.data.cubes} cubo(s), ${res.data.transforms} transformaciones (T1..T${res.data.transforms}), ${res.data.applications} ejemplos de aplicación.`,
        });
        return;
      }
      setSpecCount(res.data.total || 0);
      setToast({
        type: "success",
        title: "Especificación importada",
        message: `${res.data.imported} reporte(s) leídos (${res.data.with_mapping} con tabla de columnas). Total cargado: ${res.data.total}.`,
      });
    } catch (err) {
      setToast({ type: "error", title: "No se pudo importar", message: err.response?.data?.detail || err.message });
    }
  };

  const handleSuggestNames = async (reportCode) => {
    if (!reportCode || suggestingNames) return;
    setSuggestingNames(true);
    try {
      const res = await api.post("/product/suggest-names", { report_code: reportCode, use_ai: true }, { timeout: 600000 });
      const d = res.data;
      setSelectMappings((prev) => ({ ...prev, [reportCode]: d.pairs || [] }));
      setBusinessColumns((d.business_columns || []).map((c) => ({ name: c.name, type: c.type || "text" })));
      setCsvAliases((prev) => ({ ...prev, ...(d.aliases || {}) }));
      setReportColumnSources((prev) => ({ ...prev, [reportCode]: d.sample_source }));
      setNameSuggestions((prev) => ({ ...prev, [reportCode]: d }));
      // Columnas que se guardan en la tabla pero no salen en el CSV (ej. nv1 = nombre de la jerarquía)
      setCsvOptions((prev) => ({ ...prev, hidden: d.csv_hidden || [] }));
      setCsvCurrency(null);
      // Analyze convierte Bs <-> US$ con el tipo de cambio de cada fecha: el producto necesita CurrencyExchange
      if (d.published?.currency_exchange) {
        setUseCurrencyExchange(true);
        const div = (d.published.facts || []).some((f) => f.factor === "fx_div" && (f.agreement || 0) >= 0.8);
        setCurrencyFrom(div ? "BOB" : "USD");
        setCurrencyTo(div ? "USD" : "BOB");
      }
      setProfileMeta((prev) => ({
        ...prev,
        [reportCode]: {
          ...(prev[reportCode] || {}),
          detected_scale: d.detected_scale,
          scale_factor: d.scale_factor,
          filter_rules: d.filter_rules,
          clean_rules: d.clean_rules,
          duplicate_check: d.duplicate_check,
          detected_totals: d.detected_totals,
          total_group_labels: d.total_group_labels,
          rules_error: d.rules_error,
        },
      }));
      const review = (d.suggestions || []).filter((s) => s.include && s.confidence !== "alta").length;
      setToast({
        type: review ? "warning" : "success",
        title: `Nombres sugeridos (${reportCode})`,
        message: review ? `${review} columna(s) a revisar (amarillo/rojo).` : "Todas las columnas con confianza alta.",
      });
    } catch (err) {
      setToast({ type: "error", title: "No se pudieron sugerir nombres", message: err.response?.data?.detail || err.message });
    } finally {
      setSuggestingNames(false);
    }
  };

  const syncMappingsToBusinessColumns = (reportCode = activeMappingReport) => {
    if (!reportCode) return;
    const pairs = selectMappings[reportCode] || [];
    const validPairs = pairs.filter(
      (p) =>
        p.dst?.trim() &&
        !["id", "robot", "fecha_creacion", "fecha_modificacion", "observations"].includes(
          p.dst.trim().toLowerCase()
        )
    );

    if (validPairs.length === 0) {
      setToast({
        type: "warning",
        title: "Sin nombres asignados",
        message: "Escribe nombres de negocio en la columna derecha antes de sincronizar.",
      });
      return;
    }

    setBusinessColumns((prev) => {
      const existingMap = new Map(prev.map((c) => [c.name.toLowerCase(), c]));
      const updated = [];

      for (const p of validPairs) {
        const dstName = p.dst.trim();
        const lowerDst = dstName.toLowerCase();
        const lowerSrc = (p.src || "").toLowerCase();

        if (existingMap.has(lowerDst)) {
          updated.push(existingMap.get(lowerDst));
        } else {
          let inferredType = "text";
          if (lowerDst === "tiempo" || lowerDst === "fecha" || lowerSrc === "fecha") {
            inferredType = "date";
          } else if (
            lowerDst.includes("valor") ||
            lowerDst.includes("monto") ||
            lowerDst.includes("saldo") ||
            lowerDst.includes("tasa") ||
            lowerDst.includes("precio") ||
            lowerDst.includes("porcentaje") ||
            lowerSrc === "valor"
          ) {
            inferredType = "numeric";
          }
          updated.push({ name: dstName, type: inferredType });
        }
      }

      // Mantener columnas previas que hayan sido añadidas manualmente
      for (const col of prev) {
        if (col.name?.trim() && !updated.some((u) => u.name.toLowerCase() === col.name.trim().toLowerCase())) {
          updated.push(col);
        }
      }

      return updated;
    });

    setToast({
      type: "success",
      title: "Estructura Sincronizada",
      message: `${validPairs.length} columna(s) añadidas/actualizadas en la Estructura de la Tabla Producto.`,
    });
  };

  const buildMappingsDict = () => {
    const mappingsDict = {};
    for (const rep of selectedReports) {
      const obj = {};
      for (const p of selectMappings[rep] || []) {
        if (p.src?.trim() && p.dst?.trim()) obj[p.src.trim()] = p.dst.trim();
      }
      mappingsDict[rep] = obj;
    }
    return mappingsDict;
  };

  const buildRulesDicts = () => {
    const filterRulesDict = {};
    const cleanRulesDict = {};
    Object.entries(profileMeta).forEach(([rep, meta]) => {
      if (meta?.filter_rules?.length) filterRulesDict[rep] = meta.filter_rules;
      if (meta?.clean_rules?.length) cleanRulesDict[rep] = meta.clean_rules;
    });
    return { filterRulesDict, cleanRulesDict };
  };

  const handleCsvPreview = async (useEditedSql = csvSqlEdited) => {
    const cleanCode = (productCode || "").trim().toUpperCase();
    if (!cleanCode) {
      setToast({ type: "warning", title: "Código requerido", message: "Ingresa un código de producto (ej. DB_BO_000062)." });
      return;
    }
    setCsvLoading(true);
    try {
      const { filterRulesDict, cleanRulesDict } = buildRulesDicts();
      const res = await api.post("/product/csv-preview", {
        product_code: cleanCode,
        product_name: csvProductName,
        data_frequency: csvFrequency,
        reports: selectedReports,
        business_columns: businessColumns.filter((c) => c.name?.trim()),
        select_mappings: buildMappingsDict(),
        filter_rules: filterRulesDict,
        clean_rules: cleanRulesDict,
        aliases: csvAliases,
        csv_sql: useEditedSql ? csvSqlText : "",
        include_time_parts: csvIncludeTime,
        currency: csvCurrency,
        csv_options: csvOptions,
        limit: 50,
      });
      setCsvResult(res.data);
      setCsvSqlText(res.data.csv_sql || "");
      setCsvSqlEdited(Boolean(useEditedSql && res.data.is_custom));
    } catch (err) {
      setToast({ type: "error", title: "Error en vista previa CSV", message: err.response?.data?.detail || err.message });
    } finally {
      setCsvLoading(false);
    }
  };

  const buildCsvRequest = (overrides = {}) => {
    const { filterRulesDict, cleanRulesDict } = buildRulesDicts();
    return {
      product_code: (productCode || "").trim().toUpperCase(),
      product_name: csvProductName,
      data_frequency: csvFrequency,
      reports: selectedReports,
      business_columns: businessColumns.filter((c) => c.name?.trim()),
      select_mappings: buildMappingsDict(),
      filter_rules: filterRulesDict,
      clean_rules: cleanRulesDict,
      aliases: csvAliases,
      csv_sql: "",
      include_time_parts: csvIncludeTime,
      csv_options: csvOptions,
      currency: csvCurrency,
      ...overrides,
    };
  };

  // Compara el CSV completo que generaría el producto con el CSV que recibe el cliente. Solo lectura.
  // useCore=true: sin archivo, la referencia es lo publicado en DB_DATA_CORE (valores y nombres; formato estándar)
  const handleClientCompare = async (overrides = {}, useCore = clientCmp?.reference === "db_data_core") => {
    if (!useCore && !clientCsvFile) {
      setToast({ type: "warning", title: "Falta el CSV del cliente", message: "Elige el CSV exportado de Analyze o compara con DB_DATA_CORE." });
      return;
    }
    if (!(productCode || "").trim()) {
      setToast({ type: "warning", title: "Código requerido", message: "Ingresa un código de producto (ej. DB_BO_000062)." });
      return;
    }
    setClientCmpLoading(true);
    try {
      const form = new FormData();
      form.append("request", JSON.stringify(buildCsvRequest(overrides)));
      if (!useCore) form.append("file", clientCsvFile);
      const res = await api.post("/product/csv-compare", form, { timeout: 600000 });
      setClientCmp(res.data);
      const sel = {};
      (res.data.corrections?.rules || []).forEach((r) => { sel[r.id] = true; });
      sel.__csv_options = true;
      setClientFixSel(sel);
    } catch (err) {
      setToast({ type: "error", title: "Error al comparar con el cliente", message: err.response?.data?.detail || err.message });
    } finally {
      setClientCmpLoading(false);
    }
  };

  // Aplica las correcciones marcadas: reglas -> transform_report del reporte; formato -> csv_sql. Luego compara de nuevo.
  const applyClientCorrections = async () => {
    const corr = clientCmp?.corrections;
    if (!corr) return;
    const chosen = (corr.rules || []).filter((r) => clientFixSel[r.id]);
    // Varios reportes (_01, _02...): cada regla va a los reportes que tienen sus columnas (lo decide el backend)
    const newMeta = { ...profileMeta };
    const touched = new Set();
    chosen.filter((r) => r.kind !== "currency").forEach((r) => {
      const targets = r.reports || [selectedReports[0]];
      targets.forEach((rep) => {
        const meta = newMeta[rep] || {};
        const clean = [...(meta.clean_rules || [])];
        const filter = [...(meta.filter_rules || [])];
        const list = r.kind === "filter" ? filter : clean;
        if (!list.includes(r.code)) list.push(r.code);
        newMeta[rep] = { ...meta, clean_rules: clean, filter_rules: filter };
        touched.add(rep);
      });
    });
    setProfileMeta(newMeta);
    // Columnas nuevas del producto (ej. orden_destino_nv1): van a la tabla, como en la data antigua de Analyze
    // Pivot: la dimensión y el hecho pasan a ser columnas de hecho nuevas (se quitan de la tabla)
    const newCols = chosen.flatMap((r) => [r.add_column, ...(r.add_columns || [])]).filter(Boolean);
    const removed = new Set(chosen.flatMap((r) => r.remove_columns || []));
    const kept = businessColumns.filter((c) => !removed.has(c.name));
    const names = new Set(kept.map((c) => c.name));
    const biz = [...kept, ...newCols.filter((c) => !names.has(c.name))];
    if (newCols.length || removed.size) setBusinessColumns(biz);
    const newAliases = { ...csvAliases, ...(corr.aliases || {}) };
    setCsvAliases(newAliases);
    const opts = clientFixSel.__csv_options && corr.csv_options
      ? { ...corr.csv_options, hidden: csvOptions.hidden || [] }
      : csvOptions;
    setCsvOptions(opts);
    // Tipo de cambio: columna real del producto + plantilla CurrencyExchange en el robot
    const fx = chosen.find((r) => r.kind === "currency")?.currency || csvCurrency;
    if (fx && fx !== csvCurrency) {
      setCsvCurrency(fx);
      setUseCurrencyExchange(true);
      setCurrencyFrom(fx.from);
      setCurrencyTo(fx.to);
    }
    // Volver a comparar con lo recién aplicado (el estado de React aún no se actualizó)
    const filterRulesDict = {}, cleanRulesDict = {};
    Object.entries(newMeta).forEach(([r, m]) => {
      if (m?.filter_rules?.length) filterRulesDict[r] = m.filter_rules;
      if (m?.clean_rules?.length) cleanRulesDict[r] = m.clean_rules;
    });
    setToast({ type: "success", title: "Correcciones aplicadas",
      message: `${chosen.length} corrección(es) aplicadas en ${[...touched].join(", ") || "el producto"}. Comparando de nuevo...` });
    await handleClientCompare({
      filter_rules: filterRulesDict, clean_rules: cleanRulesDict, csv_options: opts,
      business_columns: biz.filter((c) => c.name?.trim()), aliases: newAliases, currency: fx,
    });
  };

  const handleGenerateArtifacts = async () => {
    const cleanCode = (productCode || "").trim().toUpperCase();
    if (!cleanCode) {
      setToast({ type: "warning", title: "Código requerido", message: "Ingresa un código de producto (ej. DB_BO_000062)." });
      return;
    }

    setGenerating(true);
    try {
      const mappingsDict = buildMappingsDict();

      const parsedDims = dims
        .filter((d) => d.table_name?.trim() && d.table_col?.trim() && d.df_col?.trim())
        .map((d) => {
          let replaces = {};
          if (d.replacesJson?.trim()) {
            try {
              replaces = JSON.parse(d.replacesJson);
            } catch {
              replaces = {};
            }
          }
          return {
            table_name: d.table_name.trim(),
            table_col: d.table_col.trim(),
            df_col: d.df_col.trim(),
            replaces,
          };
        });

      const filterRulesDict = {};
      const cleanRulesDict = {};
      const scaleFactorsDict = {};
      Object.entries(profileMeta).forEach(([rep, meta]) => {
        if (meta?.filter_rules?.length) filterRulesDict[rep] = meta.filter_rules;
        if (meta?.clean_rules?.length) cleanRulesDict[rep] = meta.clean_rules;
        if (meta?.scale_factor && Number(meta.scale_factor) !== 1) scaleFactorsDict[rep] = Number(meta.scale_factor);
      });

      const res = await api.post("/product/generate", {
        product_code: cleanCode,
        product_type: productType,
        reports: selectedReports,
        business_columns: businessColumns.filter((c) => c.name?.trim()),
        select_mappings: mappingsDict,
        filter_rules: filterRulesDict,
        clean_rules: cleanRulesDict,
        dims: parsedDims,
        use_currency_exchange: useCurrencyExchange,
        currency_from: currencyFrom,
        currency_to: currencyTo,
        data_frequency: csvFrequency,
        scale_factors: scaleFactorsDict,
      });

      const d = res.data;
      setProductCode(d.product_code);
      setSqlSkeleton(d.sql_skeleton || "");
      setReportScripts(d.report_scripts || {});
      setDbtMartSql(d.dbt_mart_sql || "");
      setSchemaYmlSnippet(d.schema_yml_snippet || "");
      setDagPy(d.dag_py || "");

      const repKeys = Object.keys(d.report_scripts || {});
      if (repKeys.length > 0) setActiveCodeReport(repKeys[0]);
      setActiveCodeTab(productType === "dbt" ? "dbt" : productType === "star" ? "py" : "sql");
      setActiveTab("code");
      setToast({
        type: "success",
        title: "Artefactos generados",
        message: `Plantillas listas para ${d.product_code} (${productType.toUpperCase()}).`,
      });
    } catch (err) {
      setToast({
        type: "error",
        title: "Error al generar artefactos",
        message: err.response?.data?.detail || err.message,
      });
    } finally {
      setGenerating(false);
    }
  };

  const handleSaveToRepo = async (overwrite = false) => {
    setSaving(true);
    try {
      const res = await api.post("/product/save", {
        product_code: productCode,
        product_type: productType,
        sql_skeleton: sqlSkeleton,
        report_scripts: reportScripts,
        dbt_mart_sql: dbtMartSql,
        dag_py: dagPy,
        save_dag: saveDagOption,
        target_repo: targetRepo,
        overwrite,
      });
      setToast({
        type: "success",
        title: `Guardado en Repo ${targetRepo.toUpperCase()}`,
        message: res.data.message || `Archivos guardados en ${res.data.repo_path || targetRepo.toUpperCase()}.`,
      });
      loadOverview();
    } catch (err) {
      const detail = err.response?.data?.detail;
      if (err.response?.status === 409 && detail?.existing_files) {
        // Archivos del producto ya existen (posible producto en producción): pedir confirmación
        const ok = window.confirm(
          `${detail.message}\n\nRepositorio ${targetRepo.toUpperCase()}:\n- ${detail.existing_files.join("\n- ")}\n\n` +
            "¿Sobrescribir estos archivos? Esta acción reemplaza el código actual."
        );
        setSaving(false);
        if (ok) handleSaveToRepo(true);
        return;
      }
      setToast({
        type: "error",
        title: "Error al guardar en repositorio",
        message: (typeof detail === "string" ? detail : detail?.message) || err.message,
      });
    } finally {
      setSaving(false);
    }
  };

  const handleTriggerDag = async () => {
    if (!triggerDagId.trim() || !triggerReportCode.trim() || !triggerFromDate.trim()) {
      setToast({
        type: "warning",
        title: "Datos incompletos",
        message: "Completa DAG ID, Código de Reporte y Fecha 'from' (YYYY-MM-DD).",
      });
      return;
    }
    setTriggering(true);
    setTriggerResult(null);
    try {
      const res = await api.post("/product/trigger-dag", {
        dag_id: triggerDagId.trim(),
        report_code: triggerReportCode.trim(),
        from_date: triggerFromDate.trim(),
        host: sshHost,
        port: parseInt(sshPort, 10) || 22,
        username: sshUser,
        password: sshPass,
      });
      if (res.data.logs) {
        setLocalLogs((prev) => [...prev, ...res.data.logs]);
      }
      setTriggerResult(res.data);
      setToast({
        type: res.data.success ? "success" : "warning",
        title: res.data.success ? "DAG Disparado" : "Ejecución con Advertencias",
        message: res.data.success
          ? `DAG ${triggerDagId} enviado a Airflow (${sshHost}).`
          : res.data.output || "Revisa los logs de consola.",
      });
    } catch (err) {
      const detail = err.response?.data?.detail || err.message;
      setTriggerResult({ success: false, output: detail });
      setToast({ type: "error", title: "Error al disparar DAG", message: detail });
    } finally {
      setTriggering(false);
    }
  };

  const copyToClipboard = (text, label) => {
    if (!text) return;
    navigator.clipboard.writeText(text);
    setToast({ type: "info", title: "Copiado", message: `${label} copiado al portapapeles.` });
  };

  const existingList = existingSource === "v2" ? v2Products : v1Products;
  const countryCode = (productCode.match(/^[A-Z]+_([A-Z]{2})_/i)?.[1] || "BO").toLowerCase();

  const filteredReports = availableReports
    .filter((r) => {
      if (!reportSearch.trim()) return true;
      const q = reportSearch.toLowerCase();
      return r.code.toLowerCase().includes(q) || (r.name || "").toLowerCase().includes(q);
    })
    .slice(0, 40);

  const filteredCatalog = (dbCatalog.products || []).filter((p) => {
    if (!catalogSearch.trim()) return true;
    const q = catalogSearch.toLowerCase();
    return Object.values(p).some((v) => String(v || "").toLowerCase().includes(q));
  });

  // Determine available code artifact tabs based on productType
  const codeTabs = [];
  if (productType === "python") {
    codeTabs.push({ id: "sql", label: `${productCode}.sql`, path: `./models/product/${productCode}/${productCode}.sql`, lang: "sql" });
    codeTabs.push({ id: "py", label: "Scripts Reporte (.py)", path: `./models/product/${productCode}/${activeCodeReport || "<reporte>"}.py`, lang: "python" });
  } else if (productType === "dbt") {
    codeTabs.push({ id: "dbt", label: `marts/${productCode}.sql`, path: `./dbt/product/models/marts/${productCode}.sql`, lang: "sql" });
    codeTabs.push({ id: "schema", label: "schema.yml (snippet)", path: `./dbt/product/models/schema.yml`, lang: "yaml" });
  } else if (productType === "star") {
    codeTabs.push({ id: "py", label: "Pre-load Python (.py)", path: `./models/product/${productCode}/${activeCodeReport || "<reporte>"}.py`, lang: "python" });
    codeTabs.push({ id: "dbt", label: `marts/${productCode}.sql`, path: `./dbt/product/models/marts/${productCode}.sql`, lang: "sql" });
    codeTabs.push({ id: "schema", label: "schema.yml (snippet)", path: `./dbt/product/models/schema.yml`, lang: "yaml" });
  }
  codeTabs.push({ id: "dag", label: `DAG (${productCode}.py)`, path: `./dags/${countryCode}/product/${productCode}.py`, lang: "python" });

  const currentTabMeta = codeTabs.find((t) => t.id === activeCodeTab) || codeTabs[0];

  const getActiveCodeValue = () => {
    if (!currentTabMeta) return "";
    if (currentTabMeta.id === "sql") return sqlSkeleton;
    if (currentTabMeta.id === "py") return reportScripts[activeCodeReport] || "";
    if (currentTabMeta.id === "dbt") return dbtMartSql;
    if (currentTabMeta.id === "schema") return schemaYmlSnippet;
    if (currentTabMeta.id === "dag") return dagPy;
    return "";
  };

  const setActiveCodeValue = (val) => {
    if (!currentTabMeta) return;
    if (currentTabMeta.id === "sql") setSqlSkeleton(val || "");
    else if (currentTabMeta.id === "py" && activeCodeReport) {
      setReportScripts((prev) => ({ ...prev, [activeCodeReport]: val || "" }));
    } else if (currentTabMeta.id === "dbt") setDbtMartSql(val || "");
    else if (currentTabMeta.id === "schema") setSchemaYmlSnippet(val || "");
    else if (currentTabMeta.id === "dag") setDagPy(val || "");
  };

  const combinedLogs = [
    ...externalLogs,
    ...localLogs.map((l) => (typeof l === "string" ? { message: l, level: "info" } : l)),
  ];

  return (
    <div className="space-y-6">
      <Toast toast={toast} onClose={() => setToast(null)} />

      {/* Header */}
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4 border-b border-[#e8e8e8] pb-5">
        <div>
          <div className="flex items-center gap-2.5">
            <Layers className="w-6 h-6 text-[#024ad8]" />
            <h1 className="text-2xl font-bold tracking-tight text-[#1a1a1a]">
              Robots de Producto
            </h1>
            <Badge variant="primary">FASE 4 · DB_...</Badge>
            <Badge variant="outline">Fase 1 Base</Badge>
          </div>
          <p className="text-sm text-[#636363] mt-1">
            Crea nuevos productos analíticos (Python, DBT o Modelo Estrella) o importa existentes desde V2/V1.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-[4px] border border-[#dcdcdc] bg-[#f7f7f7] p-0.5">
            <button
              type="button"
              onClick={() => setFlowMode("new")}
              className={`px-3 py-1.5 text-xs font-semibold rounded-[3px] transition-colors ${
                flowMode === "new"
                  ? "bg-[#1a1a1a] text-white"
                  : "text-[#3d3d3d] hover:text-[#1a1a1a]"
              }`}
            >
              Crear desde Cero
            </button>
            <button
              type="button"
              onClick={() => setFlowMode("existing")}
              className={`px-3 py-1.5 text-xs font-semibold rounded-[3px] transition-colors ${
                flowMode === "existing"
                  ? "bg-[#1a1a1a] text-white"
                  : "text-[#3d3d3d] hover:text-[#1a1a1a]"
              }`}
            >
              Cargar Existente ({v2Products.length + v1Products.length})
            </button>
          </div>

          <button
            type="button"
            onClick={loadOverview}
            disabled={loadingOverview}
            className="hp-btn hp-btn-outline-ink text-xs h-9 px-3"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loadingOverview ? "animate-spin" : ""}`} />
            <span>Actualizar</span>
          </button>
        </div>
      </div>

      {/* Existing V2 / V1 loader bar */}
      {flowMode === "existing" && (
        <div className="hp-card p-4 border border-[#e8e8e8] rounded-[6px] bg-[#fafafa] space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <FolderGit2 className="w-4 h-4 text-[#024ad8]" />
              <span className="text-xs font-bold uppercase tracking-wider text-[#1a1a1a]">
                Importar Producto Existente
              </span>
              <div className="inline-flex rounded-[4px] border border-[#dcdcdc] bg-white p-0.5 ml-2">
                <button
                  type="button"
                  onClick={() => {
                    setExistingSource("v2");
                    setSelectedExistingCode("");
                  }}
                  className={`px-2.5 py-1 text-[11px] font-semibold rounded-[3px] ${
                    existingSource === "v2" ? "bg-[#024ad8] text-white" : "text-[#3d3d3d]"
                  }`}
                >
                  Repo V2 ({v2Products.length})
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setExistingSource("v1");
                    setSelectedExistingCode("");
                  }}
                  className={`px-2.5 py-1 text-[11px] font-semibold rounded-[3px] ${
                    existingSource === "v1" ? "bg-[#024ad8] text-white" : "text-[#3d3d3d]"
                  }`}
                >
                  Fábrica V1 ({v1Products.length})
                </button>
              </div>
            </div>

            <div className="flex items-center gap-2 flex-1 max-w-xl">
              <select
                value={selectedExistingCode}
                onChange={(e) => setSelectedExistingCode(e.target.value)}
                className="flex-1 h-9 px-3 text-xs border border-[#dcdcdc] rounded-[4px] bg-white text-[#1a1a1a]"
              >
                <option value="">
                  {existingList.length
                    ? `-- Selecciona un producto de ${existingSource.toUpperCase()} --`
                    : `No se detectaron productos en ${existingSource.toUpperCase()}`}
                </option>
                {existingList.map((p) => (
                  <option key={p.code} value={p.code}>
                    {p.code} [{p.product_type.toUpperCase()}] ({p.reports.length} reportes)
                  </option>
                ))}
              </select>
              <button
                type="button"
                disabled={!selectedExistingCode || generating}
                onClick={() => handleLoadExistingProduct(selectedExistingCode, existingSource)}
                className="hp-btn hp-btn-primary text-xs h-9 px-4 disabled:opacity-50"
              >
                <span>Cargar</span>
                <ArrowRight className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Sub-navigation Tabs */}
      <div className="flex items-center gap-2 border-b border-[#e8e8e8]">
        {[
          { id: "config", label: "1. Diseño y Mapeo", icon: Layers },
          { id: "code", label: "2. Artefactos y Guardado", icon: Code },
          { id: "csv", label: "3. CSV del Producto (vista previa)", icon: FileCode2 },
          { id: "deploy", label: "4. Catálogo BD y Airflow", icon: Server },
        ].map((tab) => {
          const Icon = tab.icon;
          const active = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              onClick={() => setActiveTab(tab.id)}
              className={`relative px-4 py-2.5 text-xs font-semibold flex items-center gap-2 transition-colors ${
                active ? "text-[#024ad8]" : "text-[#636363] hover:text-[#1a1a1a]"
              }`}
            >
              <Icon className="w-4 h-4" />
              <span>{tab.label}</span>
              {active && <span className="absolute bottom-0 left-0 right-0 h-[2px] bg-[#024ad8]" />}
            </button>
          );
        })}
      </div>

      {/* =================================================================== */}
      {/* TAB 1: DISEÑO Y MAPEO                                               */}
      {/* =================================================================== */}
      {activeTab === "config" && (
        <div className="space-y-6">
          {/* Selector de Tipo de Producto */}
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            {PRODUCT_TYPES.map((pt) => {
              const selected = productType === pt.id;
              return (
                <button
                  key={pt.id}
                  type="button"
                  onClick={() => setProductType(pt.id)}
                  className={`text-left p-4 rounded-[6px] border transition-all ${
                    selected
                      ? "border-[#024ad8] bg-[#f4f8ff] shadow-sm ring-1 ring-[#024ad8]/30"
                      : "border-[#e8e8e8] bg-white hover:border-[#c2c2c2]"
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="text-sm font-bold text-[#1a1a1a] flex items-center gap-1.5">
                      {pt.id === "star" && <Star className="w-4 h-4 text-amber-500" />}
                      {pt.id === "dbt" && <GitBranch className="w-4 h-4 text-[#024ad8]" />}
                      {pt.id === "python" && <FileCode2 className="w-4 h-4 text-emerald-600" />}
                      {pt.title}
                    </span>
                    {selected && <CheckCircle2 className="w-4 h-4 text-[#024ad8]" />}
                  </div>
                  <p className="text-xs text-[#636363] mt-1">{pt.subtitle}</p>
                  <div className="mt-3 pt-2.5 border-t border-[#e8e8e8] space-y-1">
                    <div className="text-[10px] font-mono text-[#3d3d3d]">{pt.flow}</div>
                    <div className="text-[10px] text-[#024ad8] font-semibold">{pt.artifacts}</div>
                  </div>
                </button>
              );
            })}
          </div>

          {/* Identificación + Reportes Origen */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
            {/* Left: Identificación y reportes */}
            <div className="lg:col-span-5 border border-[#e8e8e8] rounded-[6px] p-5 bg-white space-y-4">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-bold uppercase tracking-wider text-[#1a1a1a]">
                  Identificación y Reportes Origen
                </h3>
                <Badge variant="outline">País: {countryCode.toUpperCase()}</Badge>
              </div>

              <div>
                <label className="block text-xs font-semibold text-[#3d3d3d] mb-1">
                  Código del Producto (DB_&lt;PAIS&gt;_&lt;NUM&gt;)
                </label>
                <input
                  type="text"
                  value={productCode}
                  onChange={(e) => setProductCode(e.target.value.toUpperCase())}
                  placeholder="DB_BO_000062"
                  className="w-full h-9 px-3 text-sm font-mono border border-[#dcdcdc] rounded-[4px] focus:outline-none focus:border-[#024ad8]"
                />
              </div>

              <div>
                <label className="block text-xs font-semibold text-[#3d3d3d] mb-1">
                  Agregar Reporte Manualmente
                </label>
                <div className="flex gap-2">
                  <input
                    type="text"
                    value={manualReportInput}
                    onChange={(e) => setManualReportInput(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && addReport(manualReportInput)}
                    placeholder="D_BO_000000447_25"
                    className="flex-1 h-9 px-3 text-xs font-mono border border-[#dcdcdc] rounded-[4px] focus:outline-none focus:border-[#024ad8]"
                  />
                  <button
                    type="button"
                    onClick={() => addReport(manualReportInput)}
                    className="hp-btn hp-btn-ink text-xs h-9 px-3"
                  >
                    <Plus className="w-3.5 h-3.5" />
                    <span>Agregar</span>
                  </button>
                </div>
              </div>

              {/* Selected reports chips */}
              <div>
                <label className="block text-xs font-semibold text-[#3d3d3d] mb-1.5">
                  Reportes incluidos ({selectedReports.length})
                </label>
                {selectedReports.length === 0 ? (
                  <p className="text-xs text-[#636363] italic bg-[#f7f7f7] p-2.5 rounded-[4px] border border-dashed border-[#dcdcdc]">
                    Aún no seleccionaste reportes origen. Elige uno de la lista o agrégalo arriba.
                  </p>
                ) : (
                  <div className="flex flex-wrap gap-1.5">
                    {selectedReports.map((rep) => (
                      <span
                        key={rep}
                        className="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs font-mono font-semibold bg-[#c9e0fc] text-[#0e3191] rounded-[4px]"
                      >
                        {rep}
                        <button
                          type="button"
                          onClick={() => removeReport(rep)}
                          className="hover:text-rose-700"
                          title="Quitar reporte"
                        >
                          ×
                        </button>
                      </span>
                    ))}
                  </div>
                )}
              </div>

              {/* Searchable list of migrated reports */}
              <div className="pt-2 border-t border-[#e8e8e8] space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-bold uppercase text-[#636363]">
                    Reportes Migrados Disponibles ({availableReports.length})
                  </span>
                </div>
                <div className="relative">
                  <Search className="w-3.5 h-3.5 text-[#636363] absolute left-2.5 top-2.5" />
                  <input
                    type="text"
                    value={reportSearch}
                    onChange={(e) => setReportSearch(e.target.value)}
                    placeholder="Buscar por código o nombre..."
                    className="w-full h-8 pl-8 pr-3 text-xs border border-[#dcdcdc] rounded-[4px]"
                  />
                </div>
                <div className="max-h-48 overflow-y-auto border border-[#e8e8e8] rounded-[4px] divide-y divide-[#f0f0f0]">
                  {filteredReports.length === 0 ? (
                    <div className="p-3 text-xs text-[#636363] text-center">
                      No se encontraron reportes disponibles.
                    </div>
                  ) : (
                    filteredReports.map((r) => {
                      const added = selectedReports.includes(r.code);
                      return (
                        <div
                          key={r.code}
                          className="flex items-center justify-between px-2.5 py-1.5 hover:bg-[#f7f7f7] text-xs"
                        >
                          <div className="min-w-0 pr-2">
                            <div className="flex items-center gap-1.5">
                              <span className="font-mono font-semibold text-[#1a1a1a] truncate">
                                {r.code}
                              </span>
                              {r.migrated_to && (
                                <span className="text-[10px] font-mono px-1.5 py-0.2 bg-emerald-50 text-emerald-700 border border-emerald-200 rounded shrink-0">
                                  {r.migrated_to.slice(0, 10)}
                                </span>
                              )}
                            </div>
                            {r.name && (
                              <div className="text-[11px] text-[#636363] truncate">{r.name}</div>
                            )}
                          </div>
                          <button
                            type="button"
                            onClick={() => (added ? removeReport(r.code) : addReport(r.code))}
                            className={`px-2 py-0.5 rounded text-[11px] font-semibold shrink-0 ${
                              added
                                ? "bg-emerald-100 text-emerald-800"
                                : "bg-[#f0f0f0] text-[#1a1a1a] hover:bg-[#024ad8] hover:text-white"
                            }`}
                          >
                            {added ? "Incluido" : "+ Añadir"}
                          </button>
                        </div>
                      );
                    })
                  )}
                </div>
              </div>
            </div>

            {/* Right: Dynamic schema / mapping / dims builder */}
            <div className="lg:col-span-7 space-y-5">
              {/* Estructura de la Tabla Producto (Disponible para Python, DBT y Estrella) */}
              <div className="border border-[#e8e8e8] rounded-[6px] p-5 bg-white space-y-4">
                <div className="flex items-center justify-between">
                  <div>
                    <h3 className="text-xs font-bold uppercase tracking-wider text-[#1a1a1a]">
                      Estructura de la Tabla Producto (`database.&quot;{productCode}&quot;`)
                    </h3>
                    <p className="text-[11px] text-[#636363] mt-0.5">
                      {productType === "star"
                        ? "Columnas de negocio para la tabla de hechos y staging intermedia."
                        : "Las 5 columnas obligatorias del sistema se agregan automáticamente junto con el trigger."}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() =>
                      setBusinessColumns((prev) => [...prev, { name: "", type: "text" }])
                    }
                    className="hp-btn hp-btn-outline text-[11px] h-8 px-3"
                  >
                    <Plus className="w-3.5 h-3.5" />
                    <span>Columna</span>
                  </button>
                </div>

                  {/* Mandatory columns chips */}
                  <div className="flex flex-wrap gap-1.5 bg-[#f7f7f7] p-2.5 rounded-[4px] border border-[#e8e8e8]">
                    <span className="text-[10px] font-bold uppercase text-[#636363] mr-1 self-center">
                      Obligatorias:
                    </span>
                    {(mandatoryColumns.length
                      ? mandatoryColumns
                      : [
                          { name: "id" },
                          { name: "robot" },
                          { name: "fecha_creacion" },
                          { name: "fecha_modificacion" },
                          { name: "observations" },
                        ]
                    ).map((mc) => (
                      <span
                        key={mc.name}
                        className="text-[11px] font-mono px-2 py-0.5 bg-white border border-[#dcdcdc] rounded text-[#3d3d3d]"
                      >
                        {mc.name}
                      </span>
                    ))}
                  </div>

                  {/* Editable business columns */}
                  <div className="space-y-2">
                    {businessColumns.map((col, idx) => (
                      <div key={idx} className="flex items-center gap-2">
                        <input
                          type="text"
                          value={col.name}
                          onChange={(e) => {
                            const next = [...businessColumns];
                            next[idx] = { ...next[idx], name: e.target.value };
                            setBusinessColumns(next);
                          }}
                          placeholder="nombre_columna (snake_case)"
                          className="flex-1 h-8 px-2.5 text-xs font-mono border border-[#dcdcdc] rounded-[4px]"
                        />
                        <select
                          value={col.type}
                          onChange={(e) => {
                            const next = [...businessColumns];
                            next[idx] = { ...next[idx], type: e.target.value };
                            setBusinessColumns(next);
                          }}
                          className="w-48 h-8 px-2 text-xs font-mono border border-[#dcdcdc] rounded-[4px] bg-white"
                        >
                          {SQL_TYPES.map((t) => (
                            <option key={t} value={t}>
                              {t}
                            </option>
                          ))}
                        </select>
                        <button
                          type="button"
                          onClick={() =>
                            setBusinessColumns((prev) => prev.filter((_, i) => i !== idx))
                          }
                          className="p-1.5 text-[#636363] hover:text-rose-600"
                          title="Eliminar columna"
                        >
                          <Trash2 className="w-4 h-4" />
                        </button>
                      </div>
                    ))}
                  </div>
                </div>

                {/* Select Mapping (Disponible para los 3 modelos: Python, DBT y Estrella) */}
                <div className="border border-[#e8e8e8] rounded-[6px] p-5 bg-white space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h3 className="text-xs font-bold uppercase tracking-wider text-[#1a1a1a]">
                        Mapeo `select` por Reporte (`tabla_origen → columna_producto`)
                      </h3>
                      {activeMappingReport && (
                        <div className="flex flex-wrap items-center gap-2 mt-1">
                          {reportColumnSources[activeMappingReport] && (
                            <span className="text-[10px] px-2 py-0.5 rounded bg-[#e6f4ea] text-[#137333] font-medium">
                              Fuente: {reportColumnSources[activeMappingReport]}
                            </span>
                          )}
                          {profileMeta[activeMappingReport]?.detected_scale && (
                            <span className="text-[10px] px-2 py-0.5 rounded bg-[#c9e0fc] text-[#0e3191] font-medium">
                              Escala: {profileMeta[activeMappingReport].detected_scale}
                            </span>
                          )}
                          {profileMeta[activeMappingReport]?.filter_rules?.length > 0 && (
                            <span className="text-[10px] px-2 py-0.5 rounded bg-[#fef7e0] text-[#b06000] font-medium">
                              Filtros: {profileMeta[activeMappingReport].filter_rules.length} regla(s) auto-detectada(s)
                            </span>
                          )}
                          {profileMeta[activeMappingReport]?.duplicate_check?.checked && (
                            <span
                              className={`text-[10px] px-2 py-0.5 rounded font-medium ${
                                profileMeta[activeMappingReport].duplicate_check.ok
                                  ? "bg-[#e6f4ea] text-[#137333]"
                                  : "bg-[#fce8e6] text-[#c5221f]"
                              }`}
                              title={profileMeta[activeMappingReport].duplicate_check.message}
                            >
                              {profileMeta[activeMappingReport].duplicate_check.ok
                                ? "Clave MERGE única"
                                : `Claves repetidas: ${profileMeta[activeMappingReport].duplicate_check.duplicate_groups}`}
                            </span>
                          )}
                        </div>
                      )}
                      {activeMappingReport && (() => {
                        const meta = profileMeta[activeMappingReport] || {};
                        const dc = meta.duplicate_check;
                        const totals = Object.entries(meta.detected_totals || {});
                        const labels = Object.entries(meta.total_group_labels || {});
                        if (!(dc?.checked && !dc.ok) && totals.length === 0 && labels.length === 0 && !meta.rules_error) return null;
                        return (
                          <div className="mt-2 space-y-1.5 text-[11px]">
                            {dc?.checked && !dc.ok && (
                              <div className="p-2 rounded border border-[#f4c7c3] bg-[#fdf3f2] text-[#a50e0e]">
                                <div className="font-semibold flex items-center gap-1">
                                  <AlertTriangle className="w-3.5 h-3.5" /> {dc.message}
                                </div>
                                {dc.suggested_columns?.length > 0 && (
                                  <div className="mt-1">
                                    Columnas crudas que harían única la clave: <code>{dc.suggested_columns.join(", ")}</code> (agrégalas al mapeo).
                                  </div>
                                )}
                                {dc.examples?.length > 0 && (
                                  <div className="mt-1 font-mono text-[10px] text-[#636363] truncate" title={JSON.stringify(dc.examples)}>
                                    Ej.: {JSON.stringify(dc.examples[0])}
                                  </div>
                                )}
                              </div>
                            )}
                            {totals.length > 0 && (
                              <div className="p-2 rounded border border-[#feefc3] bg-[#fffbf0] text-[#7a4b00]">
                                Filas "Total" que se filtrarán (revisa que no sean datos que el producto deba publicar):{" "}
                                {totals.map(([col, vals]) => (
                                  <span key={col} className="mr-2"><code>{col}</code>: {vals.join(" | ")}</span>
                                ))}
                              </div>
                            )}
                            {labels.length > 0 && (
                              <div className="p-2 rounded border border-[#e8e8e8] bg-[#fafafa] text-[#636363]">
                                No se filtran porque están en la mayoría de filas (son etiquetas de grupo):{" "}
                                {labels.map(([col, vals]) => (
                                  <span key={col} className="mr-2"><code>{col}</code>: {vals.join(" | ")}</span>
                                ))}
                              </div>
                            )}
                            {meta.rules_error && (
                              <div className="p-2 rounded border border-[#f4c7c3] bg-[#fdf3f2] text-[#a50e0e]">Regla con error: {meta.rules_error}</div>
                            )}
                          </div>
                        );
                      })()}
                      {activeMappingReport && nameSuggestions[activeMappingReport] && (() => {
                        const ns = nameSuggestions[activeMappingReport];
                        const confStyle = {
                          alta: "bg-[#e6f4ea] text-[#137333]",
                          media: "bg-[#fef7e0] text-[#b06000]",
                          baja: "bg-[#fce8e6] text-[#c5221f]",
                        };
                        return (
                          <div className="mt-3 border border-[#e8e8e8] rounded-[6px] overflow-hidden text-[11px]">
                            <div className="px-3 py-2 bg-[#f7f7f7] flex flex-wrap items-center justify-between gap-2">
                              <strong className="text-[#1a1a1a]">Nombres sugeridos (aplicados al mapeo)</strong>
                              <span className="text-[#636363]">
                                Muestra: {ns.sample_source} · {ns.ai_status}
                              </span>
                            </div>
                            {ns.spec && (
                              <div className="px-3 py-2 border-t border-[#e8e8e8] bg-[#f4f8ff] text-[#0e3191]">
                                <strong>Especificación ({ns.spec.sheet}):</strong> {ns.spec.db_code} · {ns.spec.report_name}
                                {ns.spec.facts?.length > 0 && <> · Hechos: <code>{ns.spec.facts.join(", ")}</code></>}
                                {ns.spec.notes?.length > 0 && (
                                  <div className="mt-1 text-[#636363]">{ns.spec.notes.slice(0, 10).join(" · ")}</div>
                                )}
                              </div>
                            )}
                            {ns.published && (
                              <div className="px-3 py-2 border-t border-[#e8e8e8] bg-[#eefaf3] text-[#0d5c2e]">
                                <strong>Comparación con DB_DATA_CORE (cubos procesados):</strong> {ns.published.cube} · dataset {ns.published.dataset_id}
                                {" "}· {ns.published.name} · {Number(ns.published.rows || 0).toLocaleString()} filas
                                {ns.comparison && (
                                  <div className="mt-1">
                                    Dimensiones correctas — solo la herramienta (sin IA):{" "}
                                    <strong>{ns.comparison.without_published?.pct ?? "-"}%</strong>
                                    {" "}({ns.comparison.without_published?.hits}/{ns.comparison.without_published?.dimensions})
                                    {" "}· usando lo publicado: <strong>{ns.comparison.final?.pct ?? "-"}%</strong>
                                  </div>
                                )}
                                <div className="mt-1">Encabezados en DB_DATA_CORE: <code>{(ns.published.headers || []).join(" | ")}</code></div>
                                {(ns.published.facts || []).length > 0 && (
                                  <ul className="mt-1 list-disc pl-4">
                                    {ns.published.facts.map((f) => (
                                      <li key={f.published}>
                                        <strong>{f.published}</strong> ={" "}
                                        {f.factor == null ? "sin cruce con valor" : (
                                          <>
                                            valor{f.filter ? ` con ${Object.entries(f.filter).map(([k, v]) => `${k}='${v}'`).join(", ")}` : ""}
                                            {" "}{f.factor_label} · coincide {Math.round((f.agreement || 0) * 100)}% de {f.rows} valores
                                          </>
                                        )}
                                      </li>
                                    ))}
                                  </ul>
                                )}
                                {ns.published.facts_message && <div className="mt-1 text-[#636363]">Hechos: {ns.published.facts_message}</div>}
                                {ns.published.currency_exchange && (
                                  <div className="mt-1 font-semibold">
                                    El US$ se calcula con el tipo de cambio de compra del BCB de cada fecha (no 6.86 fijo):
                                    se activó "Incluir plantilla CurrencyExchange".
                                  </div>
                                )}
                                {(ns.published.unmatched || []).length > 0 && (
                                  <div className="mt-1 text-[#b06000]">
                                    Columnas de DB_DATA_CORE sin origen directo en la migración (catálogo T9/T16, columna calculada o combinación de nv):{" "}
                                    <code>{ns.published.unmatched.join(", ")}</code>
                                  </div>
                                )}
                              </div>
                            )}
                            {!ns.published && ns.published_error && (
                              <div className="px-3 py-2 border-t border-[#e8e8e8] text-[#636363]">Sin comparación con DB_DATA_CORE: {ns.published_error}</div>
                            )}
                            {ns.dictionary && (
                              <div className="px-3 py-2 border-t border-[#e8e8e8] bg-[#fbf7ff] text-[#4a2a7a]">
                                <strong>Diccionario de transformaciones:</strong> {ns.dictionary.cube} · {ns.dictionary.name}
                                {" "}· {ns.dictionary.db_code} · {ns.dictionary.status}
                                <div className="mt-1 flex flex-wrap gap-1">
                                  {(ns.dictionary.transforms || []).map((t) => (
                                    <span key={t.code} title={t.definition}
                                      className="px-1.5 py-0.5 rounded bg-white border border-[#e0d4f5] cursor-help">
                                      {t.title}
                                    </span>
                                  ))}
                                </div>
                                {ns.dictionary.notes?.length > 0 && (
                                  <ul className="mt-1 list-disc pl-4 text-[#636363]">
                                    {ns.dictionary.notes.slice(0, 12).map((n, i) => <li key={i}>{n}</li>)}
                                  </ul>
                                )}
                              </div>
                            )}
                            <table className="w-full text-left border-collapse">
                              <thead className="bg-[#fafafa] border-t border-[#e8e8e8]">
                                <tr>
                                  <th className="px-2 py-1.5">Columna migración</th>
                                  <th className="px-2 py-1.5">Nombre</th>
                                  <th className="px-2 py-1.5">Alias (Analyze)</th>
                                  <th className="px-2 py-1.5">Fuente</th>
                                  <th className="px-2 py-1.5">Motivo</th>
                                </tr>
                              </thead>
                              <tbody className="divide-y divide-[#f0f0f0]">
                                {ns.suggestions.map((s) => (
                                  <tr key={s.src} className={s.include ? "" : "opacity-50"}>
                                    <td className="px-2 py-1.5 font-mono" title={(s.samples || []).join(" | ")}>{s.src}</td>
                                    <td className="px-2 py-1.5 font-mono">{s.include ? s.name : <span className="line-through">excluida</span>}</td>
                                    <td className="px-2 py-1.5">{s.include ? s.alias : "-"}</td>
                                    <td className="px-2 py-1.5 whitespace-nowrap">
                                      <span className={`px-1.5 py-0.5 rounded font-medium ${confStyle[s.confidence] || confStyle.baja}`}>
                                        {s.origin} · {s.confidence}
                                      </span>
                                    </td>
                                    <td className="px-2 py-1.5 text-[#636363]">{s.reason}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                            <div className="px-3 py-1.5 border-t border-[#e8e8e8] text-[#999]">
                              Verde = decidido antes (DB_DATA_CORE publicado, producto existente, especificación, diccionario o patrón seguro). Amarillo/rojo = revísalo. Pasa el mouse sobre la columna para ver valores de ejemplo.
                            </div>
                          </div>
                        );
                      })()}
                    </div>

                    {activeMappingReport && (
                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          disabled={inspectingReport}
                          onClick={() => inspectReportColumns(activeMappingReport)}
                          className="hp-btn hp-btn-outline text-[11px] h-8 px-3"
                          title="Perfilar datos automáticamente con IA / Heurística y asignar nombres de negocio"
                        >
                          <Sparkles className="w-3.5 h-3.5 text-[#024ad8]" />
                          <span>
                            {inspectingReport ? "Perfilando..." : "Auto-Perfilar (IA)"}
                          </span>
                        </button>
                        <button
                          type="button"
                          disabled={suggestingNames}
                          onClick={() => handleSuggestNames(activeMappingReport)}
                          className="hp-btn hp-btn-outline text-[11px] h-8 px-3"
                          title="Nombres de negocio y alias desde: productos existentes, especificación (Excel), diccionario de transformaciones, patrones e IA"
                        >
                          <Wand2 className="w-3.5 h-3.5 text-[#024ad8]" />
                          <span>{suggestingNames ? "Sugiriendo..." : "Sugerir nombres"}</span>
                        </button>
                        <label
                          className="hp-btn hp-btn-outline text-[11px] h-8 px-3 cursor-pointer"
                          title={`Importar Excel: especificación de producto (bloques "Codigo Tabla:", cargadas ${specCount}) o Diccionario de Transformaciones (hoja "Plan Maestro de Cubos"${dictInfo ? `, cargado: ${dictInfo.cubes} cubos` : ", no cargado"}).`}
                        >
                          <FileCode2 className="w-3.5 h-3.5" />
                          <span>Especificación ({specCount}){dictInfo ? ` · Diccionario (${dictInfo.cubes})` : ""}</span>
                          <input type="file" accept=".xlsx,.xlsm,.xls" className="hidden"
                            onChange={(e) => { handleImportSpecs(e.target.files?.[0]); e.target.value = ""; }} />
                        </label>
                        <button
                          type="button"
                          onClick={() => syncMappingsToBusinessColumns(activeMappingReport)}
                          className="hp-btn hp-btn-primary text-[11px] h-8 px-3"
                          title="Actualizar o agregar estas columnas renombradas a la Estructura de la Tabla arriba"
                        >
                          <Wand2 className="w-3.5 h-3.5" />
                          <span>Sincronizar a Estructura</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => addMappingRow(activeMappingReport)}
                          className="hp-btn hp-btn-outline-ink text-[11px] h-8 px-2.5"
                        >
                          <Plus className="w-3.5 h-3.5" />
                          <span>Par</span>
                        </button>
                      </div>
                    )}
                  </div>

                  <datalist id="business-columns-suggestions">
                    {businessColumns
                      .filter((c) => c.name?.trim())
                      .map((c) => (
                        <option
                          key={`bc-${c.name}`}
                          value={c.name}
                          label={`Estructura actual (${c.type})`}
                        />
                      ))}
                    <option value="tiempo" label="Fecha estándar" />
                    <option value="valor" label="Métrica numérica" />
                    <option value="moneda" label="Denominación o moneda (MN, ME, UFV)" />
                    <option value="tasa" label="Tasa de interés o referencia" />
                    <option value="tipo_tasa" label="Tipo de tasa" />
                    <option value="segmento" label="Segmento de mercado" />
                    <option value="sector" label="Sector económico" />
                    <option value="plazo" label="Plazo temporal" />
                    <option value="departamento" label="Departamento / Ubicación" />
                    <option value="entidad" label="Entidad financiera / Empresa" />
                    <option value="banco" label="Nombre del banco" />
                    <option value="cuenta" label="Cuenta contable" />
                    <option value="operacion" label="Tipo de operación" />
                    <option value="ramo" label="Ramo de seguro" />
                    <option value="modalidad" label="Modalidad" />
                    <option value="monto_bs" label="Monto en moneda nacional" />
                    <option value="monto_us" label="Monto en dólares" />
                    <option value="saldo" label="Saldo financiero" />
                  </datalist>

                  {selectedReports.length === 0 ? (
                    <div className="text-xs text-[#636363] bg-[#f7f7f7] p-3 rounded-[4px] border border-dashed border-[#dcdcdc]">
                      Agrega al menos un reporte origen en el panel izquierdo para configurar su diccionario <code>select</code>.
                    </div>
                  ) : (
                    <>
                      <div className="flex flex-wrap gap-1.5">
                        {selectedReports.map((rep) => (
                          <button
                            key={rep}
                            type="button"
                            onClick={() => setActiveMappingReport(rep)}
                            className={`px-2.5 py-1 text-xs font-mono rounded-[4px] border ${
                              activeMappingReport === rep
                                ? "bg-[#1a1a1a] text-white border-[#1a1a1a]"
                                : "bg-white text-[#3d3d3d] border-[#dcdcdc] hover:border-[#1a1a1a]"
                            }`}
                          >
                            {rep}
                          </button>
                        ))}
                      </div>

                      <div className="space-y-2 max-h-64 overflow-y-auto pr-1">
                        {(selectMappings[activeMappingReport] || []).map((row, idx) => {
                          const isGeneric = row.dst?.trim().match(/^(nv\d+|titulo\d+)$/i);
                          const isEmpty = !row.dst?.trim();
                          return (
                            <div key={idx} className="flex items-center gap-2">
                              <input
                                type="text"
                                value={row.src}
                                onChange={(e) =>
                                  updateMappingRow(activeMappingReport, idx, "src", e.target.value)
                                }
                                placeholder="columna_reporte (ej. nv1)"
                                className="w-1/3 h-8 px-2.5 text-xs font-mono border border-[#dcdcdc] rounded-[4px] bg-[#f9f9f9]"
                                title="Columna física en el reporte de origen"
                              />
                              <ArrowRight className="w-3.5 h-3.5 text-[#636363] shrink-0" />
                              <div className="flex-1 relative">
                                <input
                                  type="text"
                                  list="business-columns-suggestions"
                                  value={row.dst}
                                  onChange={(e) =>
                                    updateMappingRow(activeMappingReport, idx, "dst", e.target.value)
                                  }
                                  placeholder={
                                    row.src === "fecha"
                                      ? "tiempo"
                                      : row.src === "valor"
                                      ? "valor / monto_bs"
                                      : "asignar nombre de negocio (ej. moneda, sector)..."
                                  }
                                  className={`w-full h-8 px-2.5 text-xs font-mono border rounded-[4px] ${
                                    isGeneric
                                      ? "border-rose-400 bg-rose-50/40 text-rose-900 focus:border-rose-500"
                                      : isEmpty
                                      ? "border-amber-400 bg-amber-50/30 text-[#1a1a1a] focus:border-[#024ad8]"
                                      : "border-[#dcdcdc] text-[#1a1a1a] focus:border-[#024ad8]"
                                  }`}
                                />
                              </div>

                              {/* Indicador de estado */}
                              <div className="w-28 shrink-0 text-right">
                                {isGeneric ? (
                                  <span className="text-[10px] text-rose-700 bg-rose-50 border border-rose-200 px-1.5 py-0.5 rounded font-semibold whitespace-nowrap">
                                    ⚠️ Técnico
                                  </span>
                                ) : isEmpty ? (
                                  <span className="text-[10px] text-amber-700 bg-amber-50 border border-amber-200 px-1.5 py-0.5 rounded font-semibold whitespace-nowrap">
                                    ⚠️ Por nombrar
                                  </span>
                                ) : (
                                  <span className="text-[10px] text-emerald-700 bg-emerald-50 border border-emerald-200 px-1.5 py-0.5 rounded font-semibold whitespace-nowrap inline-flex items-center gap-0.5">
                                    <Check className="w-3 h-3" /> Negocio
                                  </span>
                                )}
                              </div>

                              <button
                                type="button"
                                onClick={() => removeMappingRow(activeMappingReport, idx)}
                                className="p-1.5 text-[#636363] hover:text-rose-600 shrink-0"
                                title="Eliminar fila de mapeo"
                              >
                                <Trash2 className="w-3.5 h-3.5" />
                              </button>
                            </div>
                          );
                        })}
                      </div>
                    </>
                  )}

                  {/* CurrencyExchange option for Python */}
                  {productType === "python" && (
                    <div className="pt-3 border-t border-[#e8e8e8] flex flex-wrap items-center gap-4">
                      <label className="inline-flex items-center gap-2 text-xs font-semibold text-[#1a1a1a] cursor-pointer">
                        <input
                          type="checkbox"
                          checked={useCurrencyExchange}
                          onChange={(e) => setUseCurrencyExchange(e.target.checked)}
                          className="rounded border-[#dcdcdc]"
                        />
                        <span>Incluir plantilla CurrencyExchange</span>
                      </label>
                      {useCurrencyExchange && (
                        <div className="flex items-center gap-2 text-xs">
                          <input
                            type="text"
                            value={currencyFrom}
                            onChange={(e) => setCurrencyFrom(e.target.value.toUpperCase())}
                            className="w-16 h-7 px-2 font-mono border border-[#dcdcdc] rounded"
                          />
                          <span>→</span>
                          <input
                            type="text"
                            value={currencyTo}
                            onChange={(e) => setCurrencyTo(e.target.value.toUpperCase())}
                            className="w-16 h-7 px-2 font-mono border border-[#dcdcdc] rounded"
                          />
                        </div>
                      )}
                    </div>
                  )}
                </div>

              {/* Star Model Dimensions Builder */}
              {productType === "star" && (
                <div className="border border-[#e8e8e8] rounded-[6px] p-5 bg-white space-y-4">
                  <div className="flex items-center justify-between">
                    <div>
                      <h3 className="text-xs font-bold uppercase tracking-wider text-[#1a1a1a] flex items-center gap-1.5">
                        <Star className="w-4 h-4 text-amber-500" />
                        Relaciones Dimensionales (`dims` / `add_dim_cols`)
                      </h3>
                      <p className="text-[11px] text-[#636363] mt-0.5">
                        Define las dimensiones que se cruzarán en <code>pre_load</code> antes de escribir <code>stg_{productCode}</code>.
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() =>
                        setDims((prev) => [
                          ...prev,
                          { table_name: "", table_col: "nombre", df_col: "", replacesJson: "" },
                        ])
                      }
                      className="hp-btn hp-btn-outline text-[11px] h-8 px-3"
                    >
                      <Plus className="w-3.5 h-3.5" />
                      <span>Dimensión</span>
                    </button>
                  </div>

                  <datalist id="dim-tables-list">
                    {dimensions.map((d) => (
                      <option key={`${d.schema}.${d.table_name}`} value={d.table_name} />
                    ))}
                  </datalist>

                  <div className="space-y-3">
                    {dims.map((d, idx) => (
                      <div
                        key={idx}
                        className="p-3 bg-[#fafafa] border border-[#e8e8e8] rounded-[4px] space-y-2"
                      >
                        <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
                          <div>
                            <label className="block text-[10px] font-bold uppercase text-[#636363] mb-0.5">
                              table_name
                            </label>
                            <input
                              type="text"
                              list="dim-tables-list"
                              value={d.table_name}
                              onChange={(e) => {
                                const next = [...dims];
                                next[idx] = { ...next[idx], table_name: e.target.value };
                                setDims(next);
                              }}
                              placeholder="dim_compania_seguro"
                              className="w-full h-8 px-2 text-xs font-mono border border-[#dcdcdc] rounded bg-white"
                            />
                          </div>
                          <div>
                            <label className="block text-[10px] font-bold uppercase text-[#636363] mb-0.5">
                              table_col
                            </label>
                            <input
                              type="text"
                              value={d.table_col}
                              onChange={(e) => {
                                const next = [...dims];
                                next[idx] = { ...next[idx], table_col: e.target.value };
                                setDims(next);
                              }}
                              placeholder="nombre / codigo"
                              className="w-full h-8 px-2 text-xs font-mono border border-[#dcdcdc] rounded bg-white"
                            />
                          </div>
                          <div className="flex items-end gap-1.5">
                            <div className="flex-1">
                              <label className="block text-[10px] font-bold uppercase text-[#636363] mb-0.5">
                                df_col
                              </label>
                              <input
                                type="text"
                                value={d.df_col}
                                onChange={(e) => {
                                  const next = [...dims];
                                  next[idx] = { ...next[idx], df_col: e.target.value };
                                  setDims(next);
                                }}
                                placeholder="aseguradora"
                                className="w-full h-8 px-2 text-xs font-mono border border-[#dcdcdc] rounded bg-white"
                              />
                            </div>
                            <button
                              type="button"
                              onClick={() => setDims((prev) => prev.filter((_, i) => i !== idx))}
                              className="h-8 px-2 text-[#636363] hover:text-rose-600"
                              title="Eliminar dimensión"
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        </div>
                        <div>
                          <input
                            type="text"
                            value={d.replacesJson || ""}
                            onChange={(e) => {
                              const next = [...dims];
                              next[idx] = { ...next[idx], replacesJson: e.target.value };
                              setDims(next);
                            }}
                            placeholder='replaces opcional (JSON), ej: {"Nombre Viejo": "Nombre Oficial"}'
                            className="w-full h-7 px-2 text-[11px] font-mono border border-[#e8e8e8] rounded bg-white"
                          />
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Primary CTA */}
              <div className="flex justify-end">
                <button
                  type="button"
                  disabled={generating}
                  onClick={handleGenerateArtifacts}
                  className="hp-btn hp-btn-primary text-xs px-6"
                >
                  <Sparkles className="w-4 h-4" />
                  <span>{generating ? "Generando..." : "Generar Artefactos de Código"}</span>
                  <ArrowRight className="w-4 h-4" />
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* =================================================================== */}
      {/* TAB 2: EDITOR DE ARTEFACTOS Y GUARDADO                              */}
      {/* =================================================================== */}
      {activeTab === "code" && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3 bg-[#f7f7f7] border border-[#e8e8e8] rounded-[6px] p-3">
            <div className="flex flex-wrap items-center gap-1.5">
              {codeTabs.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => setActiveCodeTab(t.id)}
                  className={`px-3 py-1.5 text-xs font-semibold rounded-[4px] transition-colors ${
                    currentTabMeta?.id === t.id
                      ? "bg-[#1a1a1a] text-white"
                      : "bg-white text-[#3d3d3d] border border-[#dcdcdc] hover:border-[#1a1a1a]"
                  }`}
                >
                  {t.label}
                </button>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <label className="inline-flex items-center gap-1.5 text-xs text-[#3d3d3d] mr-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={saveDagOption}
                  onChange={(e) => setSaveDagOption(e.target.checked)}
                />
                <span>Guardar también archivo DAG</span>
              </label>

              <button
                type="button"
                onClick={() => copyToClipboard(getActiveCodeValue(), currentTabMeta?.label || "Código")}
                className="hp-btn hp-btn-outline-ink text-xs h-9 px-3"
              >
                <Copy className="w-3.5 h-3.5" />
                <span>Copiar</span>
              </button>

              <button
                type="button"
                onClick={handleGenerateArtifacts}
                disabled={generating}
                className="hp-btn hp-btn-outline text-xs h-9 px-3"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${generating ? "animate-spin" : ""}`} />
                <span>Regenerar</span>
              </button>

              <div className="flex items-center gap-1 bg-white p-0.5 rounded-[4px] border border-[#dcdcdc]">
                <button
                  type="button"
                  onClick={() => setTargetRepo("v1")}
                  className={`px-2 py-1 text-xs font-semibold rounded-[3px] transition-colors ${
                    targetRepo === "v1" ? "bg-[#024ad8] text-white" : "text-[#636363] hover:text-[#1a1a1a]"
                  }`}
                  title="Guardar en data-processing-platform-nico (V1)"
                >
                  Repo V1
                </button>
                <button
                  type="button"
                  onClick={() => setTargetRepo("v2")}
                  className={`px-2 py-1 text-xs font-semibold rounded-[3px] transition-colors ${
                    targetRepo === "v2" ? "bg-[#024ad8] text-white" : "text-[#636363] hover:text-[#1a1a1a]"
                  }`}
                  title="Guardar en data-processing-platform-dev-nico (V2)"
                >
                  Repo V2
                </button>
              </div>

              <button
                type="button"
                onClick={() => handleSaveToRepo(false)}
                disabled={saving}
                className="hp-btn hp-btn-primary text-xs h-9 px-4"
              >
                <Save className="w-3.5 h-3.5" />
                <span>{saving ? "Guardando..." : `Guardar en ${targetRepo.toUpperCase()}`}</span>
              </button>
            </div>
          </div>

          {/* Report sub-selector when editing .py scripts */}
          {currentTabMeta?.id === "py" && Object.keys(reportScripts).length > 0 && (
            <div className="flex flex-wrap items-center gap-2 px-1">
              <span className="text-xs font-semibold text-[#636363]">Script del reporte:</span>
              {Object.keys(reportScripts).map((rep) => (
                <button
                  key={rep}
                  type="button"
                  onClick={() => setActiveCodeReport(rep)}
                  className={`px-2.5 py-1 text-xs font-mono rounded-[4px] border ${
                    activeCodeReport === rep
                      ? "bg-[#024ad8] text-white border-[#024ad8]"
                      : "bg-white text-[#1a1a1a] border-[#dcdcdc]"
                  }`}
                >
                  {rep}.py
                </button>
              ))}
            </div>
          )}

          {/* Path bar + Monaco Editor */}
          <div className="border border-[#e8e8e8] rounded-[6px] overflow-hidden bg-white">
            <div className="px-4 py-2 bg-[#1a1a1a] text-white flex items-center justify-between text-xs font-mono">
              <span>{currentTabMeta?.path || ""}</span>
              <span className="text-[11px] text-slate-400 uppercase">
                {productType} · {currentTabMeta?.lang}
              </span>
            </div>
            <Editor
              height="480px"
              language={currentTabMeta?.lang || "python"}
              value={getActiveCodeValue()}
              onChange={setActiveCodeValue}
              theme="vs-dark"
              options={{
                minimap: { enabled: false },
                fontSize: 13,
                scrollBeyondLastLine: false,
                automaticLayout: true,
              }}
            />
          </div>
        </div>
      )}

      {/* =================================================================== */}
      {/* TAB 3: CSV DEL PRODUCTO (csv_sql) — SOLO VISTA PREVIA               */}
      {/* =================================================================== */}
      {activeTab === "csv" && (() => {
        const technical = new Set(["id", "robot", "fecha_creacion", "fecha_modificacion", "observations"]);
        const csvCols = businessColumns.filter((c) => c.name?.trim() && !technical.has(c.name.trim().toLowerCase()));
        const issues = csvResult?.validation?.issues || [];
        const levelStyle = {
          error: "border-[#f4c7c3] bg-[#fdf3f2] text-[#a50e0e]",
          warning: "border-[#feefc3] bg-[#fffbf0] text-[#7a4b00]",
          info: "border-[#e8e8e8] bg-[#fafafa] text-[#636363]",
        };
        const pv = csvResult?.preview;
        const current = pv ? pv[csvPreviewKind] : null;
        const inputCls = "h-9 px-3 text-xs border border-[#dcdcdc] rounded-[4px] bg-white text-[#1a1a1a]";
        return (
          <div className="space-y-5">
            <div className="flex items-start gap-3 p-3.5 rounded-[6px] border border-[#c9e0fc] bg-[#f4f8ff] text-xs text-[#0e3191]">
              <Info className="w-4 h-4 shrink-0 mt-0.5 text-[#024ad8]" />
              <div>
                <strong>Solo vista previa.</strong> Aquí se genera y valida el <code>csv_sql</code> que el nodo <code>post_load</code> usa
                para crear <code>{(productCode || "").toUpperCase()}_plus.csv</code> y <code>_free.csv</code>. No se inserta nada en
                <code> platform_db</code> ni se sube ningún archivo: el SQL de registro se muestra como texto para que lo revises.
              </div>
            </div>

            {/* Comparación con el CSV que recibe el cliente */}
            <div className="hp-card p-4 space-y-3">
              <div className="flex flex-wrap items-center gap-3">
                <h3 className="text-sm font-bold text-[#1a1a1a]">Comparar con la muestra de Analyze (CSV o Excel)</h3>
                <input type="file" accept=".csv,text/csv,.xlsx,.xls" className="text-[11px]"
                  onChange={(e) => { setClientCsvFile(e.target.files?.[0] || null); setClientCmp(null); }} />
                <button type="button" disabled={clientCmpLoading || !clientCsvFile} onClick={() => handleClientCompare({}, false)}
                  className="hp-btn hp-btn-primary text-[11px] h-8 px-3">
                  <Search className="w-3.5 h-3.5" />
                  <span>{clientCmpLoading ? "Comparando..." : "Comparar con la muestra"}</span>
                </button>
                <button type="button" disabled={clientCmpLoading} onClick={() => handleClientCompare({}, true)}
                  className="hp-btn hp-btn-ink text-[11px] h-8 px-3" title="Sin archivo: usa lo publicado en DB_DATA_CORE para el cubo del reporte">
                  <Database className="w-3.5 h-3.5" />
                  <span>Comparar con DB_DATA_CORE</span>
                </button>
              </div>
              <p className="text-[11px] text-[#636363]">
                Genera el CSV completo del producto (simulado, solo lectura) y lo compara con una referencia. Con el CSV del
                cliente se compara todo (formato incluido). Sin CSV, la referencia es DB_DATA_CORE: sus valores coinciden con los
                del cliente, pero su formato no es fiable, así que se revisan valores, nombres, periodos y montos, y el formato
                queda en el estándar del cliente (Año; Mes con nombre; orden antes de su dimensión; '.' si no hay valor; sin Tiempo).
              </p>
              {clientCmp && (() => {
                const c = clientCmp;
                const corr = c.corrections || {};
                const idn = c.identity;
                const allEqual = idn ? idn.structure_identical && idn.data_identical : !(c.summary || []).length;
                return (
                  <div className="space-y-3 text-[11px]">
                    <div className="font-semibold">
                      Referencia: {c.reference === "db_data_core"
                        ? `DB_DATA_CORE · ${c.reference_info?.cube} · dataset ${c.reference_info?.dataset_id} (${c.reference_info?.name})`
                        : `Muestra de Analyze · ${c.client_file || ""}`}
                    </div>
                    {(c.reference_info?.notes || []).map((n, i) => (
                      <div key={i} className="p-2 rounded border border-[#f3d9a4] bg-[#fff8e8] text-[#7a4b00]">{n}</div>
                    ))}
                    {idn && (
                      <div className={`p-3 rounded border space-y-1.5 ${idn.structure_identical ? "border-[#b7e1c1] bg-[#f1faf3]" : "border-[#f2b8b5] bg-[#fdf3f2]"}`}>
                        <div className={`text-sm font-bold ${idn.structure_identical ? "text-[#1e6b34]" : "text-[#a50e0e]"}`}>
                          {idn.structure_identical ? "Estructura IDÉNTICA a Analyze" : "La estructura NO es idéntica a Analyze"}
                          <span className="font-normal text-[11px] text-[#636363]"> (columnas, orden, filas, Año/Mes/Día, dimensiones)</span>
                        </div>
                        <div className={idn.data_identical ? "text-[#1e6b34]" : "text-[#7a4b00]"}>
                          Montos: {idn.data_identical ? "idénticos." : "hay diferencias. Vienen de la data de origen (V2), no de la estructura; quedan como aviso."}
                        </div>
                        <div className="text-[#636363]">
                          Celda por celda en el rango de la muestra ({(idn.client_range || []).join(" a ")}): {idn.compared_rows} filas comparadas.
                          {idn.new_periods ? ` ${idn.new_periods} periodos posteriores son data nueva (no cuentan como diferencia).` : ""}
                        </div>
                        <ul className="space-y-0.5">
                          {(idn.checks || []).map((k) => (
                            <li key={k.id} className={k.ok ? "text-[#1e6b34]" : k.group === "datos" ? "text-[#7a4b00]" : "text-[#a50e0e]"}>
                              {k.ok ? "✓" : "✗"} {k.label}{k.detail ? ` — ${k.detail}` : ""}
                            </li>
                          ))}
                        </ul>
                        {(idn.diffs || []).length > 0 && (
                          <div className="overflow-auto max-h-64 border border-[#e8e8e8] rounded bg-white">
                            <table className="w-full text-[10px]">
                              <thead className="sticky top-0 bg-[#f7f7f7]">
                                <tr><th className="text-left p-1">Fila (periodo | dimensiones)</th><th className="text-left p-1">Columna</th>
                                  <th className="text-left p-1">Nuestro</th><th className="text-left p-1">Analyze</th></tr>
                              </thead>
                              <tbody>
                                {idn.diffs.map((d, i) => (
                                  <tr key={i} className="border-t border-[#f0f0f0]">
                                    <td className="p-1">{d.row}</td><td className="p-1">{d.column}</td>
                                    <td className="p-1 font-mono">{d.ours}</td><td className="p-1 font-mono">{d.client}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        )}
                      </div>
                    )}
                    <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
                      <div className="p-2 rounded border border-[#e8e8e8]">Filas: <strong>{c.rows?.ours}</strong> nuestras · <strong>{c.rows?.client}</strong> cliente</div>
                      <div className="p-2 rounded border border-[#e8e8e8]">Cruzan: <strong>{c.join?.both ?? "-"}</strong> · solo nuestras {c.join?.only_ours ?? "-"} · solo cliente {c.join?.only_client ?? "-"}</div>
                      <div className="p-2 rounded border border-[#e8e8e8]">Periodos: {c.periods?.ours?.join(" a ")} vs {c.periods?.client?.join(" a ")}</div>
                      <div className="p-2 rounded border border-[#e8e8e8]">
                        {(c.facts || []).map((f) => (
                          <div key={f.column}>{f.column}: <strong>{f.equal}</strong>/{f.compared} iguales</div>
                        ))}
                      </div>
                    </div>
                    <div>
                      <div className="font-semibold">Columnas de la referencia: <code>{(c.columns?.client || []).join(" | ")}</code></div>
                      <div>Las nuestras: <code>{(c.columns?.ours || []).join(" | ")}</code></div>
                    </div>
                    {allEqual ? (
                      <div className="p-2 rounded border border-[#b7e1c1] bg-[#f1faf3] text-[#1e6b34] font-semibold">Sin diferencias: la salida es idéntica a la muestra de Analyze.</div>
                    ) : (
                      <ul className="list-disc pl-4 space-y-0.5 text-[#7a4b00]">
                        {(c.summary || []).map((s, i) => <li key={i}>{s}</li>)}
                      </ul>
                    )}
                    {((corr.rules || []).length > 0 || corr.csv_options || (corr.pending || []).length > 0) && !allEqual && (
                      <div className="p-3 rounded border border-[#c9e0fc] bg-[#f4f8ff] space-y-1.5">
                        <div className="font-semibold text-[#0e3191]">Correcciones propuestas (revísalas antes de aplicar)</div>
                        {(corr.rules || []).map((r) => (
                          <label key={r.id} className="flex items-start gap-2">
                            <input type="checkbox" checked={!!clientFixSel[r.id]}
                              onChange={(e) => setClientFixSel((p) => ({ ...p, [r.id]: e.target.checked }))} />
                            <span>
                              <Badge variant="outline">{r.kind === "filter" ? "filtro" : r.kind === "currency" ? "tipo de cambio" : "limpieza"}</Badge> {r.label}
                              {selectedReports.length > 1 && r.reports && (
                                <span className="ml-1 text-[10px] text-[#0e3191]">→ {r.reports.length ? r.reports.join(", ") : "ningún reporte"}</span>
                              )}
                              <code className="block text-[10px] text-[#636363] break-all">{r.code}</code>
                            </span>
                          </label>
                        ))}
                        {corr.csv_options && (
                          <label className="flex items-start gap-2">
                            <input type="checkbox" checked={!!clientFixSel.__csv_options}
                              onChange={(e) => setClientFixSel((p) => ({ ...p, __csv_options: e.target.checked }))} />
                            <span>
                              <Badge variant="outline">formato CSV</Badge>{" "}
                              Mes {corr.csv_options.month_names ? "con nombre" : "con número"} ·{" "}
                              {corr.csv_options.include_tiempo ? "con" : "sin"} columna Tiempo ·{" "}
                              {Object.values(corr.csv_options.orden || {}).map((o) => o.header).join(", ") || "sin columnas de orden"} ·
                              columnas en el orden del cliente
                            </span>
                          </label>
                        )}
                        {(corr.pending || []).map((p, i) => (
                          <div key={i} className="text-[#a50e0e]">Pendiente: {p}</div>
                        ))}
                        <button type="button" onClick={applyClientCorrections} disabled={clientCmpLoading}
                          className="hp-btn hp-btn-ink text-[11px] h-8 px-3 mt-1">
                          <Check className="w-3.5 h-3.5" />
                          <span>Aplicar marcadas y comparar de nuevo</span>
                        </button>
                      </div>
                    )}
                  </div>
                );
              })()}
            </div>

            <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
              {/* Configuración */}
              <div className="hp-card p-4 space-y-3">
                <h3 className="text-sm font-bold text-[#1a1a1a]">Datos del producto</h3>
                <label className="block text-[11px] font-semibold text-[#636363]">
                  Nombre (data_base.name)
                  <input type="text" value={csvProductName} onChange={(e) => setCsvProductName(e.target.value)}
                    placeholder="Ej. Inyección de energía por central" className={`${inputCls} w-full mt-1`} />
                </label>
                <label className="block text-[11px] font-semibold text-[#636363]">
                  Frecuencia (data_frequency)
                  <select value={csvFrequency} onChange={(e) => setCsvFrequency(e.target.value)} className={`${inputCls} w-full mt-1`}>
                    {["diario", "semanal", "mensual", "trimestral", "semestral", "anual"].map((f) => (
                      <option key={f} value={f}>{f}</option>
                    ))}
                  </select>
                </label>
                <label className="flex items-center gap-2 text-[11px] text-[#1a1a1a]">
                  <input type="checkbox" checked={csvIncludeTime} onChange={(e) => setCsvIncludeTime(e.target.checked)} />
                  Descomponer tiempo (Año / Mes / Día según frecuencia)
                </label>
                <div>
                  <div className="text-[11px] font-semibold text-[#636363] mb-1">Nombres de presentación (alias en Analyze)</div>
                  <div className="max-h-64 overflow-auto space-y-1.5 pr-1">
                    {csvCols.length === 0 && <div className="text-[11px] text-[#999]">Define columnas de negocio en la pestaña 1.</div>}
                    {csvCols.map((c) => (
                      <div key={c.name} className="flex items-center gap-2">
                        <code className="text-[11px] w-32 truncate" title={`${c.name} (${c.type})`}>{c.name}</code>
                        <input type="text" value={csvAliases[c.name] || ""}
                          onChange={(e) => setCsvAliases((prev) => ({ ...prev, [c.name]: e.target.value }))}
                          placeholder="automático" className={`${inputCls} flex-1 h-7`} />
                      </div>
                    ))}
                  </div>
                </div>
                <div className="flex flex-wrap gap-2 pt-1">
                  <button type="button" disabled={csvLoading} onClick={() => handleCsvPreview(false)} className="hp-btn hp-btn-primary text-[11px] h-8 px-3">
                    <Wand2 className="w-3.5 h-3.5" />
                    <span>{csvLoading ? "Procesando..." : "Generar y previsualizar"}</span>
                  </button>
                  {csvSqlEdited && (
                    <button type="button" disabled={csvLoading} onClick={() => handleCsvPreview(true)} className="hp-btn hp-btn-outline text-[11px] h-8 px-3">
                      <Play className="w-3.5 h-3.5" />
                      <span>Probar SQL editado</span>
                    </button>
                  )}
                </div>
              </div>

              {/* csv_sql editable + validación */}
              <div className="hp-card p-4 lg:col-span-2 space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-sm font-bold text-[#1a1a1a]">
                    csv_sql {csvSqlEdited && <Badge variant="warning">editado</Badge>}
                    {csvResult && !csvSqlEdited && csvResult.is_custom === false && <Badge variant="success">generado</Badge>}
                  </h3>
                  <div className="flex gap-2">
                    {csvResult && csvSqlEdited && (
                      <button type="button" className="hp-btn hp-btn-outline text-[11px] h-7 px-2"
                        onClick={() => { setCsvSqlText(csvResult.generated_csv_sql); setCsvSqlEdited(false); }}>
                        <RefreshCw className="w-3.5 h-3.5" /><span>Restaurar generado</span>
                      </button>
                    )}
                    <button type="button" className="hp-btn hp-btn-outline text-[11px] h-7 px-2" onClick={() => copyToClipboard(csvSqlText, "csv_sql")}>
                      <Copy className="w-3.5 h-3.5" /><span>Copiar</span>
                    </button>
                  </div>
                </div>
                <Editor
                  height="230px"
                  language="sql"
                  value={csvSqlText || "-- Pulsa \"Generar y previsualizar\""}
                  onChange={(v) => { setCsvSqlText(v || ""); setCsvSqlEdited(true); }}
                  theme="vs-dark"
                  options={{ minimap: { enabled: false }, fontSize: 12, scrollBeyondLastLine: false, automaticLayout: true }}
                />
                {csvResult && (
                  <div className="space-y-1.5">
                    <div className="flex items-center gap-2 text-xs font-semibold">
                      {csvResult.validation.ok ? (
                        <><CheckCircle2 className="w-4 h-4 text-[#137333]" /><span className="text-[#137333]">Sin errores: create_csv y create_free_csv lo pueden ejecutar.</span></>
                      ) : (
                        <><AlertTriangle className="w-4 h-4 text-[#c5221f]" /><span className="text-[#c5221f]">Tiene errores que harán fallar el post_load.</span></>
                      )}
                    </div>
                    {issues.map((i, idx) => (
                      <div key={idx} className={`p-2 rounded border text-[11px] ${levelStyle[i.level] || levelStyle.info}`}>
                        <strong className="uppercase mr-1">{i.level}</strong>[{i.rule}] {i.message}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>

            {csvResult && (
              <>
                {/* SQL exacto que ejecuta Airflow */}
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
                  {[
                    { key: "plus", title: "SQL del CSV plus (create_csv)", sql: csvResult.plus_sql },
                    { key: "free", title: `SQL del CSV free (create_free_csv) — free_date = ${pv?.free_date || "<sin calcular>"}${csvResult.free_periods ? ` (excluye los últimos ${csvResult.free_periods} períodos)` : ""}`, sql: csvResult.free_sql },
                  ].map((b) => (
                    <div key={b.key} className="hp-card p-4">
                      <div className="flex items-center justify-between mb-2">
                        <h4 className="text-xs font-bold text-[#1a1a1a]">{b.title}</h4>
                        <button type="button" className="hp-btn hp-btn-outline text-[11px] h-7 px-2" onClick={() => copyToClipboard(b.sql, b.title)}>
                          <Copy className="w-3.5 h-3.5" />
                        </button>
                      </div>
                      <pre className="text-[11px] font-mono bg-[#1e1e1e] text-[#d4d4d4] p-3 rounded max-h-48 overflow-auto whitespace-pre-wrap">{b.sql}</pre>
                    </div>
                  ))}
                </div>

                {/* Vista previa del resultado */}
                <div className="hp-card p-4 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <h3 className="text-sm font-bold text-[#1a1a1a]">Resultado del CSV</h3>
                      <Badge variant={pv?.mode === "database" ? "success" : "warning"}>
                        {pv?.mode === "database" ? "BD real (solo lectura)" : "Simulación local"}
                      </Badge>
                    </div>
                    <div className="flex gap-1">
                      {["plus", "free"].map((k) => (
                        <button key={k} type="button" onClick={() => setCsvPreviewKind(k)}
                          className={`px-3 h-7 text-[11px] font-semibold rounded border ${csvPreviewKind === k ? "bg-[#024ad8] text-white border-[#024ad8]" : "bg-white text-[#636363] border-[#dcdcdc]"}`}>
                          {k}{pv?.[k]?.total_rows != null ? ` (${pv[k].total_rows} filas)` : ""}
                        </button>
                      ))}
                    </div>
                  </div>
                  {pv?.note && <div className="text-[11px] text-[#636363]">{pv.note}</div>}
                  {pv?.free_note && <div className="text-[11px] text-[#7a4b00]">{pv.free_note}</div>}
                  {pv?.sources && Object.keys(pv.sources).length > 0 && (
                    <div className="text-[11px] text-[#636363]">
                      Muestras: {Object.entries(pv.sources).map(([r, s]) => `${r} ← ${s}`).join(" · ")}
                    </div>
                  )}
                  {pv?.merge_check?.checked && (
                    <div className={`p-2 rounded border text-[11px] ${pv.merge_check.ok ? levelStyle.info : levelStyle.error}`}>
                      <strong>Clave del MERGE (todos los reportes juntos):</strong> {pv.merge_check.message}
                    </div>
                  )}
                  {current && !current.ok && (
                    <div className={`p-2 rounded border text-[11px] ${levelStyle.error}`}>
                      <strong>La consulta falla:</strong> {current.error}
                    </div>
                  )}
                  {current?.ok && (
                    <div className="max-h-96 overflow-auto border border-[#e8e8e8] rounded-[4px]">
                      <table className="w-full text-left text-[11px] border-collapse">
                        <thead className="bg-[#f7f7f7] sticky top-0 border-b border-[#e8e8e8]">
                          <tr>{current.columns.map((c) => <th key={c} className="px-2 py-1.5 font-bold text-[#1a1a1a] whitespace-nowrap">{c}</th>)}</tr>
                        </thead>
                        <tbody className="divide-y divide-[#f0f0f0]">
                          {current.rows.length === 0 && (
                            <tr><td colSpan={current.columns.length} className="px-2 py-3 text-center text-[#999]">Sin filas</td></tr>
                          )}
                          {current.rows.map((row, idx) => (
                            <tr key={idx} className="hover:bg-[#fafafa]">
                              {current.columns.map((c) => (
                                <td key={c} className="px-2 py-1 whitespace-nowrap text-[#1a1a1a]">{row[c] === null || row[c] === undefined ? <span className="text-[#bbb]">NULL</span> : String(row[c])}</td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                  <div className="text-[10px] text-[#999]">Se muestran hasta 50 filas, separadas por ";" en el CSV real (UTF-8).</div>
                </div>

                {/* SQL de registro (no se ejecuta) */}
                <div className="hp-card p-4">
                  <div className="flex items-center justify-between mb-2">
                    <h3 className="text-sm font-bold text-[#1a1a1a]">Registro en platform_db (NO se ejecuta)</h3>
                    <button type="button" className="hp-btn hp-btn-outline text-[11px] h-7 px-2" onClick={() => copyToClipboard(csvResult.registration_sql, "SQL de registro")}>
                      <Copy className="w-3.5 h-3.5" /><span>Copiar</span>
                    </button>
                  </div>
                  <pre className="text-[11px] font-mono bg-[#1e1e1e] text-[#d4d4d4] p-3 rounded max-h-72 overflow-auto whitespace-pre-wrap">{csvResult.registration_sql}</pre>
                </div>
              </>
            )}
          </div>
        );
      })()}

      {/* =================================================================== */}
      {/* TAB 4: CATÁLOGO BD Y DISPARO EN AIRFLOW                             */}
      {/* =================================================================== */}
      {activeTab === "deploy" && (
        <div className="space-y-6">
          {/* Phase 2 informational notice */}
          <div className="flex items-start gap-3 p-3.5 rounded-[6px] border border-[#c9e0fc] bg-[#f4f8ff] text-xs text-[#0e3191]">
            <Info className="w-4 h-4 shrink-0 mt-0.5 text-[#024ad8]" />
            <div>
              <strong>Fase 1 activa:</strong> Puedes inspeccionar el catálogo <code>data_base</code> (solo lectura) y disparar pruebas de DAG en Airflow sobre <code>{sshHost}</code>. En <strong>Fase 2</strong> se añadirán el registro asistido en <code>data_base</code>/<code>data_base_report</code> y el despliegue automatizado SFTP/DBT una vez confirmada la estructura exacta de V2.
            </div>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
            {/* Left: DB Catalog Read-Only */}
            <div className="lg:col-span-7 border border-[#e8e8e8] rounded-[6px] p-5 bg-white space-y-3">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Database className="w-4 h-4 text-[#024ad8]" />
                  <h3 className="text-xs font-bold uppercase tracking-wider text-[#1a1a1a]">
                    Catálogo `data_base` (Solo Lectura)
                  </h3>
                </div>
                <Badge variant={dbCatalog.available ? "success" : "warning"}>
                  {dbCatalog.available ? `${dbCatalog.products.length} productos` : "No disponible"}
                </Badge>
              </div>

              {!dbCatalog.available ? (
                <div className="p-4 rounded-[4px] bg-amber-50 border border-amber-200 text-xs text-amber-800 flex items-start gap-2">
                  <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
                  <div>
                    <div className="font-semibold">No se pudo leer la tabla <code>data_base</code></div>
                    <div className="mt-0.5">{dbCatalog.error || "Verifica la conexión a PostgreSQL en Configuración."}</div>
                  </div>
                </div>
              ) : (
                <>
                  <div className="relative">
                    <Search className="w-3.5 h-3.5 text-[#636363] absolute left-2.5 top-2.5" />
                    <input
                      type="text"
                      value={catalogSearch}
                      onChange={(e) => setCatalogSearch(e.target.value)}
                      placeholder="Filtrar productos en data_base..."
                      className="w-full h-8 pl-8 pr-3 text-xs border border-[#dcdcdc] rounded-[4px]"
                    />
                  </div>
                  <div className="max-h-72 overflow-auto border border-[#e8e8e8] rounded-[4px]">
                    <table className="w-full text-left text-xs border-collapse">
                      <thead className="bg-[#f7f7f7] sticky top-0 border-b border-[#e8e8e8]">
                        <tr>
                          <th className="px-3 py-2 font-bold text-[#1a1a1a]">Código</th>
                          <th className="px-3 py-2 font-bold text-[#1a1a1a]">Nombre</th>
                          <th className="px-3 py-2 font-bold text-[#1a1a1a]">Reportes</th>
                          <th className="px-3 py-2 font-bold text-[#1a1a1a]">CSV SQL</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#f0f0f0]">
                        {filteredCatalog.slice(0, 80).map((p, idx) => (
                          <tr key={idx} className="hover:bg-[#fafafa]">
                            <td className="px-3 py-2 font-mono font-semibold text-[#024ad8] whitespace-nowrap">
                              {p.code || p.id_data_base}
                            </td>
                            <td className="px-3 py-2 text-[#1a1a1a] max-w-[220px] truncate" title={p.name || ""}>
                              {p.name || "-"}
                            </td>
                            <td className="px-3 py-2 text-[#636363]">
                              {Array.isArray(p.reports) && p.reports.length > 0 ? (
                                <span className="font-mono text-[11px]" title={p.reports.map((r) => r.code).join(", ")}>
                                  {p.reports.length} rep.
                                </span>
                              ) : (
                                "-"
                              )}
                            </td>
                            <td className="px-3 py-2">
                              {p.csv_sql ? (
                                <Badge variant="success">Sí</Badge>
                              ) : (
                                <span className="text-[#999]">No</span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              )}
            </div>

            {/* Right: Airflow Trigger Panel */}
            <div className="lg:col-span-5 border border-[#e8e8e8] rounded-[6px] p-5 bg-white space-y-4">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Play className="w-4 h-4 text-[#024ad8]" />
                  <h3 className="text-xs font-bold uppercase tracking-wider text-[#1a1a1a]">
                    Disparar DAG en Airflow
                  </h3>
                </div>
                <Badge variant="outline">{sshHost}</Badge>
              </div>

              <div className="grid grid-cols-2 gap-2.5">
                <div>
                  <label className="block text-[11px] font-semibold text-[#3d3d3d] mb-1">Host SSH</label>
                  <input
                    type="text"
                    value={sshHost}
                    onChange={(e) => setSshHost(e.target.value)}
                    className="w-full h-8 px-2.5 text-xs font-mono border border-[#dcdcdc] rounded-[4px]"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-[#3d3d3d] mb-1">Usuario SSH</label>
                  <input
                    type="text"
                    value={sshUser}
                    onChange={(e) => setSshUser(e.target.value)}
                    className="w-full h-8 px-2.5 text-xs font-mono border border-[#dcdcdc] rounded-[4px]"
                  />
                </div>
              </div>

              <div>
                <label className="block text-[11px] font-semibold text-[#3d3d3d] mb-1">Contraseña SSH</label>
                <input
                  type="password"
                  value={sshPass}
                  onChange={(e) => setSshPass(e.target.value)}
                  placeholder="Precargada desde .env"
                  className="w-full h-8 px-2.5 text-xs border border-[#dcdcdc] rounded-[4px]"
                />
              </div>

              <div className="pt-2 border-t border-[#e8e8e8] space-y-2.5">
                <div>
                  <label className="block text-[11px] font-semibold text-[#3d3d3d] mb-1">
                    DAG ID de Producto
                  </label>
                  <input
                    type="text"
                    value={triggerDagId}
                    onChange={(e) => setTriggerDagId(e.target.value)}
                    placeholder="DB_BO_000062"
                    className="w-full h-8 px-2.5 text-xs font-mono border border-[#dcdcdc] rounded-[4px]"
                  />
                </div>
                <div className="grid grid-cols-2 gap-2.5">
                  <div>
                    <label className="block text-[11px] font-semibold text-[#3d3d3d] mb-1">
                      Reporte (`conf.code`)
                    </label>
                    <input
                      type="text"
                      value={triggerReportCode}
                      onChange={(e) => setTriggerReportCode(e.target.value)}
                      placeholder="D_BO_000000001_03"
                      className="w-full h-8 px-2.5 text-xs font-mono border border-[#dcdcdc] rounded-[4px]"
                    />
                  </div>
                  <div>
                    <label className="block text-[11px] font-semibold text-[#3d3d3d] mb-1">
                      Fecha Inicio (`conf.from`)
                    </label>
                    <input
                      type="date"
                      value={triggerFromDate}
                      onChange={(e) => setTriggerFromDate(e.target.value)}
                      className="w-full h-8 px-2.5 text-xs font-mono border border-[#dcdcdc] rounded-[4px]"
                    />
                  </div>
                </div>
              </div>

              {/* Payload preview */}
              <div className="bg-[#1a1a1a] text-emerald-300 font-mono text-[11px] p-2.5 rounded-[4px]">
                {JSON.stringify(
                  { conf: { code: triggerReportCode || "<codigo-reporte>", from: triggerFromDate } },
                  null,
                  2
                )}
              </div>

              <button
                type="button"
                disabled={triggering}
                onClick={handleTriggerDag}
                className="w-full hp-btn hp-btn-primary text-xs"
              >
                <Play className="w-3.5 h-3.5" />
                <span>{triggering ? "Disparando..." : "Disparar DAG de Producto"}</span>
              </button>

              {triggerResult && (
                <div
                  className={`p-2.5 rounded-[4px] text-xs border ${
                    triggerResult.success
                      ? "bg-emerald-50 border-emerald-200 text-emerald-800"
                      : "bg-rose-50 border-rose-200 text-rose-800"
                  }`}
                >
                  {triggerResult.success ? "✅ DAG enviado correctamente." : `❌ ${triggerResult.output}`}
                </div>
              )}
            </div>
          </div>

          <TerminalLogs
            logs={combinedLogs}
            title="Logs de Producto & Airflow"
            onClear={() => {
              setLocalLogs([]);
              if (onClearLogs) onClearLogs();
            }}
          />
        </div>
      )}
    </div>
  );
}
export default ProductView;

