import React, { useState, useEffect } from "react";
import {
  Layers,
  Code,
  Database,
  Eye,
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
import { GuidedProduct } from "../components/product/GuidedProduct";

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
  // Pantalla: los 4 pasos guiados o las pestañas con todo el detalle
  const [advanced, setAdvanced] = useState(false);
  const [useExample, setUseExample] = useState(true);
  const [robotKey, setRobotKey] = useState(""); // código|tipo del robot ya generado
  const [builtSignature, setBuiltSignature] = useState("");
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
  const [productCode, setProductCode] = useState("");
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
  // Base SQLite de referencia: el producto que debemos lograr
  const [refDb, setRefDb] = useState(null); // { db_id, filename, tables, suggested_table }
  const [refDbTable, setRefDbTable] = useState("");
  const [refDbLevel, setRefDbLevel] = useState("auto"); // auto | csv | tabla
  const [refDbUploading, setRefDbUploading] = useState(false);
  const [refDbPath, setRefDbPath] = useState("");
  const [refDbKind, setRefDbKind] = useState("postgres"); // postgres | sqlite
  // Muestra de la referencia: tope de filas (las más recientes) y rango de fechas opcional
  const [refDbMaxRows, setRefDbMaxRows] = useState(50000);
  // Tablas auxiliares de prueba (catálogos locales) y cruces con el producto. No tocan la migración.
  const [auxTables, setAuxTables] = useState([]);
  const [auxLocation, setAuxLocation] = useState("");
  const [auxFile, setAuxFile] = useState(null);
  const [auxInspect, setAuxInspect] = useState(null); // columnas del archivo antes de importar
  const [auxName, setAuxName] = useState("");
  const [auxExclude, setAuxExclude] = useState({});
  const [auxBusy, setAuxBusy] = useState(false);
  const [enrichments, setEnrichments] = useState([]);
  const emptyEnrich = { table: "", df_key: "", aux_key: "", columns: {}, aliasesCsv: {}, use_aux_name: true, empty_value: "n.d.", aliasesText: "" };
  const [enrichDraft, setEnrichDraft] = useState(emptyEnrich);
  const [auxSuggest, setAuxSuggest] = useState(null); // resultado de "Configurar automáticamente"
  const [auxSuggesting, setAuxSuggesting] = useState(false);
  const [autoBuilding, setAutoBuilding] = useState(false);
  const [autoBuild, setAutoBuild] = useState(null); // resultado de "Armar producto automáticamente"
  const [autoAuxTable, setAutoAuxTable] = useState(""); // "" = el sistema elige; "__none__" = sin tabla auxiliar
  const [csvDownloading, setCsvDownloading] = useState(false);
  const [datasetName, setDatasetName] = useState(""); // vacío = código del producto
  const [datasetSaving, setDatasetSaving] = useState(false);
  const [datasetSaved, setDatasetSaved] = useState(null);
  const [refDbFrom, setRefDbFrom] = useState("");
  const [refDbTo, setRefDbTo] = useState("");
  // La contraseña solo viaja al servidor, que la guarda en memoria (nunca en disco)
  const [refPg, setRefPg] = useState({ host: "10.0.0.16", port: 5434, database: "mcpdata_copia", user: "", password: "", schema_name: "public" });
  const [refDbView, setRefDbView] = useState(null); // { table, profile, columns, rows, total_rows, offset, limit }
  const [refDbViewLoading, setRefDbViewLoading] = useState(false);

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
    loadCurrentRefDb();
    loadAuxTables();
  }, []);

  // Cruces guardados por producto (localStorage), para no configurarlos cada vez
  useEffect(() => {
    const code = (productCode || "").trim().toUpperCase();
    // En los 4 pasos el cruce sale de "Armar": cambiar el código del producto no debe perderlo
    if (!code || !advanced) return;
    let saved = [];
    try { saved = JSON.parse(localStorage.getItem(`datax_enrichments_${code}`) || "[]"); } catch (_) { /* dato dañado */ }
    setEnrichments(saved);
    // Los encabezados del CSV de esas columnas también se recuperan
    const headers = {};
    saved.forEach((e) => Object.entries(e.columns || {}).forEach(([src, dst]) => { if (e.aliasesCsv?.[src]) headers[dst] = e.aliasesCsv[src]; }));
    if (Object.keys(headers).length) setCsvAliases((prev) => ({ ...headers, ...prev }));
  }, [productCode]);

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
      setAutoBuild(null);
      setRobotKey("");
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
      // Trae todas las columnas reales: con solo nv1/fecha/valor se pierden niveles y salen filas repetidas
      if (!selectMappings[clean]) inspectReportColumns(clean);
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
          const inferred = res.data.business_columns.map((c) => ({ name: c.name, type: c.type || "text" }));
          // Con otros reportes ya elegidos se suman las columnas nuevas; no se pierden las existentes
          const others = selectedReports.some((r) => r !== reportCode);
          setBusinessColumns((prev) => (others
            ? [...prev, ...inferred.filter((c) => !prev.some((p) => p.name === c.name))]
            : inferred));
        }

        if (res.data.detected_frequency) setCsvFrequency(res.data.detected_frequency);

        setProfileMeta((prev) => ({
          ...prev,
          [reportCode]: {
            detected_scale: res.data.detected_scale,
            scale_factor: res.data.scale_factor,
            filter_rules: res.data.filter_rules,
            clean_rules: res.data.clean_rules,
            inferred_pairs: pairs,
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
          inferred_pairs: d.pairs || [],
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

      // Mantener columnas previas que hayan sido añadidas manualmente; las que propuso el perfilado y ya no usa
      // ningún reporte (se renombraron o se quitaron del mapeo) quedarían vacías en la tabla: fuera
      const auto = new Set(["categoria", "valor", ...Object.values(profileMeta).flatMap((m) => (m?.inferred_pairs || []).map((p) => p.dst))]);
      const mapped = new Set(selectedReports.flatMap((r) => (selectMappings[r] || []).map((p) => (p.dst || "").trim())));
      for (const col of prev) {
        if (auto.has(col.name) && !mapped.has(col.name)) continue;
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

  // Las reglas se dedujeron con los nombres del perfilado: si luego se renombra una columna en el mapeo, la regla
  // usa el nombre nuevo; si la columna se quitó, la regla que la usa ya no aplica.
  const rulesWithCurrentNames = (rep, meta, rules) => {
    const current = Object.fromEntries((selectMappings[rep] || []).map((p) => [p.src, (p.dst || "").trim()]));
    const names = new Map((meta?.inferred_pairs || []).filter((p) => p.dst).map((p) => [p.dst, current[p.src] || ""]));
    const live = new Set(Object.values(current));
    return (rules || []).map((rule) => {
      let dropped = false;
      const out = rule.replace(/\['([^']+)'\]/g, (m, n) => {
        if (!names.has(n)) return m;
        const now = names.get(n);
        if (!now) { if (!live.has(n)) dropped = true; return m; }
        return `['${now}']`;
      });
      return dropped ? null : out;
    }).filter(Boolean);
  };

  const buildRulesDicts = (metas = profileMeta) => {
    const filterRulesDict = {};
    const cleanRulesDict = {};
    Object.entries(metas).forEach(([rep, meta]) => {
      const filter = rulesWithCurrentNames(rep, meta, meta?.filter_rules);
      const clean = rulesWithCurrentNames(rep, meta, meta?.clean_rules);
      if (filter.length) filterRulesDict[rep] = filter;
      if (clean.length) cleanRulesDict[rep] = clean;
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
      // Misma solicitud que la comparación (incluye el cruce con la tabla auxiliar)
      const res = await api.post("/product/csv-preview",
        buildCsvRequest({ csv_sql: useEditedSql ? csvSqlText : "", limit: 50 }), { timeout: 600000 });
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
      enrichments,
      ...overrides,
    };
  };

  // Compara el CSV completo que generaría el producto con el CSV que recibe el cliente. Solo lectura.
  // useCore=true: sin archivo, la referencia es lo publicado en DB_DATA_CORE (valores y nombres; formato estándar)
  // mode: "file" (muestra de Analyze), "core" (DB_DATA_CORE) o "sqlite" (tabla de la base de referencia)
  const lastCompareMode = clientCmp?.reference === "db_data_core" ? "core" : clientCmp?.reference === "sqlite" ? "sqlite" : "file";
  const handleClientCompare = async (overrides = {}, mode = lastCompareMode) => {
    const useCore = mode === "core";
    if (mode === "sqlite" && !(refDb && refDbTable)) {
      setToast({ type: "warning", title: "Falta la base de referencia", message: "Sube la base SQLite y elige la tabla del producto a lograr." });
      return;
    }
    if (mode === "file" && !clientCsvFile) {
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
      if (mode === "file") form.append("file", clientCsvFile);
      if (mode === "sqlite") form.append("reference_db", JSON.stringify({ db_id: refDb.db_id, table: refDbTable, level: refDbLevel,
        max_rows: Number(refDbMaxRows) || 50000, date_from: refDbFrom, date_to: refDbTo }));
      const res = await api.post("/product/csv-compare", form, { timeout: 600000 });
      setClientCmp(res.data);
      const sel = {};
      (res.data.corrections?.rules || []).forEach((r) => { sel[r.id] = r.default !== false; });
      sel.__csv_options = true;
      setClientFixSel(sel);
    } catch (err) {
      setToast({ type: "error", title: "Error al comparar con el cliente", message: err.response?.data?.detail || err.message });
    } finally {
      setClientCmpLoading(false);
    }
  };

  // Base SQLite de referencia (el producto final a lograr): conectar por ruta o subir el archivo. Solo lectura.
  const applyRefDb = (data) => {
    setRefDb(data);
    setRefDbPath(data.kind === "path" ? data.path : refDbPath);
    if (data.kind === "postgres") {
      setRefDbKind("postgres");
      setRefPg((p) => ({ ...p, host: data.host, port: data.port, database: data.database, user: data.user, schema_name: data.schema || "", password: "" }));
    } else {
      setRefDbKind("sqlite");
    }
    setRefDbTable((prev) => (data.tables.some((t) => t.name === prev) ? prev : data.suggested_table || ""));
    setRefDbView(null);
  };

  const loadCurrentRefDb = async () => {
    try {
      const res = await api.get("/product/reference-db/current", { params: { product_code: (productCode || "").trim().toUpperCase() } });
      if (res.data?.connected) applyRefDb(res.data);
      else if (res.data?.kind === "postgres") {
        // Base recordada pero sin contraseña (el servidor se reinició): se rellena el formulario
        setRefDbKind("postgres");
        setRefPg((p) => ({ ...p, host: res.data.host, port: res.data.port, database: res.data.database, user: res.data.user, schema_name: res.data.schema || "" }));
      }
    } catch (_) { /* sin base conectada */ }
  };

  const handleRefDbConnect = async () => {
    if (!refDbPath.trim()) {
      setToast({ type: "warning", title: "Falta la ruta", message: "Escribe la ruta del archivo SQLite en el servidor." });
      return;
    }
    setRefDbUploading(true);
    setClientCmp(null);
    try {
      const res = await api.post("/product/reference-db/connect",
        { path: refDbPath.trim(), product_code: (productCode || "").trim().toUpperCase() });
      applyRefDb(res.data);
      setToast({ type: "success", title: "Base conectada", message: `${res.data.filename}: ${res.data.tables.length} tabla(s).` });
    } catch (err) {
      setToast({ type: "error", title: "No se pudo conectar la base SQLite", message: err.response?.data?.detail || err.message });
    } finally {
      setRefDbUploading(false);
    }
  };

  const handleRefPgConnect = async () => {
    if (!refPg.host.trim() || !refPg.database.trim() || !refPg.user.trim()) {
      setToast({ type: "warning", title: "Faltan datos", message: "Completa host, base de datos y usuario." });
      return;
    }
    setRefDbUploading(true);
    setClientCmp(null);
    try {
      const res = await api.post("/product/reference-db/connect-postgres",
        { ...refPg, port: Number(refPg.port) || 5432, product_code: (productCode || "").trim().toUpperCase() }, { timeout: 60000 });
      applyRefDb(res.data);
      setToast({ type: "success", title: "Base conectada", message: `${res.data.filename}: ${res.data.tables.length} tabla(s).` });
    } catch (err) {
      setToast({ type: "error", title: "No se pudo conectar a PostgreSQL", message: err.response?.data?.detail || err.message });
    } finally {
      setRefDbUploading(false);
      setRefPg((p) => ({ ...p, password: "" }));
    }
  };

  const loadAuxTables = async () => {
    try {
      const res = await api.get("/product/aux-tables");
      setAuxTables(res.data.tables || []);
      setAuxLocation(res.data.location || "");
    } catch (_) { /* sin tablas auxiliares */ }
  };

  const handleAuxInspect = async (file) => {
    setAuxFile(file);
    setAuxInspect(null);
    if (!file) return;
    setAuxBusy(true);
    try {
      const form = new FormData();
      form.append("file", file);
      const res = await api.post("/product/aux-tables/inspect", form, { timeout: 300000 });
      setAuxInspect(res.data);
      setAuxExclude({});
      if (!auxName) setAuxName(file.name.replace(/\.[^.]+$/, "").replace(/\d{6,}/g, "").trim());
    } catch (err) {
      setToast({ type: "error", title: "No se pudo leer el archivo", message: err.response?.data?.detail || err.message });
    } finally {
      setAuxBusy(false);
    }
  };

  const handleAuxImport = async () => {
    if (!auxFile || !auxName.trim()) {
      setToast({ type: "warning", title: "Faltan datos", message: "Elige el archivo y escribe un nombre para la tabla auxiliar." });
      return;
    }
    setAuxBusy(true);
    try {
      const form = new FormData();
      form.append("file", auxFile);
      form.append("name", auxName.trim());
      form.append("sheet", auxInspect?.sheet || "");
      form.append("exclude", JSON.stringify(Object.keys(auxExclude).filter((k) => auxExclude[k])));
      const res = await api.post("/product/aux-tables/import", form, { timeout: 300000 });
      setToast({ type: "success", title: "Tabla auxiliar guardada", message: `${res.data.name}: ${res.data.rows} filas, ${res.data.columns.length} columnas (local, de prueba).` });
      setAuxInspect(null);
      setAuxFile(null);
      await loadAuxTables();
      setEnrichDraft({ ...emptyEnrich, table: res.data.name });
    } catch (err) {
      setToast({ type: "error", title: "No se pudo importar", message: err.response?.data?.detail || err.message });
    } finally {
      setAuxBusy(false);
    }
  };

  const saveEnrichments = (list) => {
    setEnrichments(list);
    const code = (productCode || "").trim().toUpperCase();
    if (code) localStorage.setItem(`datax_enrichments_${code}`, JSON.stringify(list));
  };

  // Guarda el cruce: sus columnas pasan a la estructura del producto (texto) con su nombre de presentación
  const handleSaveEnrichment = (draft = enrichDraft) => {
    const d = draft;
    const cols = Object.fromEntries(Object.entries(d.columns).filter(([, v]) => v && v.trim()).map(([k, v]) => [k, v.trim()]));
    if (!d.table || !d.df_key || !d.aux_key || !Object.keys(cols).length) {
      setToast({ type: "warning", title: "Cruce incompleto", message: "Elige tabla, columna del producto, columna clave y al menos una columna a agregar." });
      return;
    }
    const aliases = {};
    (d.aliasesText || "").split("\n").forEach((line) => {
      const m = line.split("=>");
      if (m.length === 2 && m[0].trim() && m[1].trim()) aliases[m[0].trim()] = m[1].trim();
    });
    const cfg = { table: d.table, df_key: d.df_key, aux_key: d.aux_key, columns: cols, use_aux_name: d.use_aux_name,
      empty_value: d.empty_value, empty_values: d.empty_values || {}, aliases, aliasesText: d.aliasesText, aliasesCsv: d.aliasesCsv };
    const list = [...enrichments.filter((e) => !(e.table === cfg.table && e.df_key === cfg.df_key)), cfg];
    saveEnrichments(list);
    const names = new Set(businessColumns.map((c) => c.name));
    const added = Object.values(cols).filter((n) => !names.has(n)).map((n) => ({ name: n, type: "text" }));
    if (added.length) setBusinessColumns([...businessColumns, ...added]);
    const newAliases = { ...csvAliases };
    Object.entries(cols).forEach(([src, dst]) => { if (d.aliasesCsv?.[src]) newAliases[dst] = d.aliasesCsv[src]; });
    setCsvAliases(newAliases);
    setToast({ type: "success", title: "Cruce guardado", message: `Se agregan ${Object.keys(cols).length} columna(s) desde ${d.table}. Vuelve a generar o comparar.` });
  };

  // Configura el cruce solo: clave, columnas a agregar, nombres y encabezados (de la base de referencia) y
  // equivalencias seguras. Luego lo guarda. Solo lectura sobre la migración y la referencia.
  const handleAuxAutoConfig = async () => {
    setAuxSuggesting(true);
    setAuxSuggest(null);
    try {
      const res = await api.post("/product/aux-tables/suggest", {
        ...buildCsvRequest({ enrichments: [] }),
        aux_table: enrichDraft.table || "",
        reference: refDb && refDbTable ? { db_id: refDb.db_id, table: refDbTable } : null,
      }, { timeout: 600000 });
      const r = res.data;
      setAuxSuggest(r);
      if (!r.ok) {
        setToast({ type: "warning", title: "No se pudo configurar solo", message: r.error });
        return;
      }
      const draft = {
        ...emptyEnrich, table: r.table, df_key: r.df_key, aux_key: r.aux_key, columns: r.columns,
        aliasesCsv: r.headers || {}, use_aux_name: r.use_aux_name, empty_value: r.empty_value || "", empty_values: r.empty_values || {},
        aliasesText: Object.entries(r.aliases || {}).map(([a, b]) => `${a} => ${b}`).join("\n"),
      };
      setEnrichDraft(draft);
      if (Object.keys(r.columns || {}).length) handleSaveEnrichment(draft);
    } catch (err) {
      setToast({ type: "error", title: "No se pudo configurar solo", message: err.response?.data?.detail || err.message });
    } finally {
      setAuxSuggesting(false);
    }
  };

  const handleRefDbUpload = async (file) => {
    if (!file) return;
    setRefDbUploading(true);
    setClientCmp(null);
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("product_code", (productCode || "").trim().toUpperCase());
      const res = await api.post("/product/reference-db", form, { timeout: 600000 });
      applyRefDb(res.data);
    } catch (err) {
      setToast({ type: "error", title: "No se pudo leer la base SQLite", message: err.response?.data?.detail || err.message });
    } finally {
      setRefDbUploading(false);
    }
  };

  const loadRefDbView = async (table = refDbTable, offset = 0) => {
    if (!refDb || !table) return;
    setRefDbViewLoading(true);
    try {
      const res = await api.get(`/product/reference-db/${refDb.db_id}/table/${encodeURIComponent(table)}`,
        { params: { limit: 100, offset } });
      setRefDbView((prev) => (offset > 0 && prev?.table === table ? { ...res.data, total_rows: prev.total_rows } : res.data));
    } catch (err) {
      setToast({ type: "error", title: "No se pudo leer la tabla", message: err.response?.data?.detail || err.message });
    } finally {
      setRefDbViewLoading(false);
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
    const { filterRulesDict, cleanRulesDict } = buildRulesDicts(newMeta);
    setToast({ type: "success", title: "Correcciones aplicadas",
      message: `${chosen.length} corrección(es) aplicadas en ${[...touched].join(", ") || "el producto"}. Comparando de nuevo...` });
    await handleClientCompare({
      filter_rules: filterRulesDict, clean_rules: cleanRulesDict, csv_options: opts,
      business_columns: biz.filter((c) => c.name?.trim()), aliases: newAliases, currency: fx,
    });
  };

  // Arma todo solo: mapeo, tabla auxiliar, reglas, encabezados y formato salen de la migración y de la tabla de
  // referencia; luego lo compara. Reemplaza la configuración en pantalla; no guarda archivos ni escribe en la base.
  const handleAutoBuild = async () => {
    const code = (productCode || "").trim().toUpperCase();
    if (!code || !selectedReports.length) {
      setToast({ type: "warning", title: "Faltan datos", message: "Escribe el código del producto y agrega el reporte de la migración." });
      return;
    }
    if (!refDb || !refDbTable) {
      setToast({ type: "warning", title: "Falta la referencia", message: "Conecta la base de ejemplo y elige la tabla." });
      return;
    }
    setAutoBuilding(true);
    setAutoBuild(null);
    setRobotKey("");
    try {
      const res = await api.post("/product/auto-build", {
        product_code: code, product_name: csvProductName, reports: selectedReports,
        reference: { db_id: refDb.db_id, table: refDbTable }, aux_table: autoAuxTable,
      }, { timeout: 600000 });
      const { config: c, comparison, suggestion } = res.data;
      setSelectMappings((prev) => ({ ...prev, ...Object.fromEntries(Object.entries(c.select_mappings)
        .map(([rep, m]) => [rep, Object.entries(m).map(([src, dst]) => ({ src, dst }))])) }));
      setBusinessColumns(c.business_columns);
      setProfileMeta(Object.fromEntries(c.reports.map((rep) => [rep, {
        clean_rules: c.clean_rules?.[rep] || [], filter_rules: c.filter_rules?.[rep] || [], inferred_pairs: [] }])));
      saveEnrichments((c.enrichments || []).map((e) => ({ ...e, aliasesCsv: e.headers || {},
        aliasesText: Object.entries(e.aliases || {}).map(([a, b]) => `${a} => ${b}`).join("\n") })));
      setAuxSuggest(suggestion);
      setCsvAliases(c.aliases);
      setCsvOptions(c.csv_options || {});
      setCsvFrequency(c.data_frequency);
      setCsvIncludeTime(true);
      setCsvCurrency(null);
      setUseCurrencyExchange(false);
      setCsvSqlEdited(false);
      setCsvResult(null);
      setRefDbFrom(res.data.date_from);
      setRefDbTo(res.data.date_to);
      setClientCmp(comparison);
      setClientFixSel({});
      setAutoBuild({ ...res.data, code });
    } catch (err) {
      setToast({ type: "error", title: "No se pudo armar el producto", message: err.response?.data?.detail || err.message });
    } finally {
      setAutoBuilding(false);
    }
  };

  // Guarda las filas del producto en DATA_DB_<PAIS>.datasets (prueba). Si la tabla ya existe, pide confirmación.
  const handleSaveDataset = async (overwrite = false) => {
    setDatasetSaving(true);
    setDatasetSaved(null);
    try {
      const res = await api.post("/product/save-dataset",
        { ...buildCsvRequest(), table_name: datasetName.trim(), overwrite }, { timeout: 600000 });
      setDatasetSaved(res.data);
    } catch (err) {
      const detail = err.response?.data?.detail || err.message;
      if (err.response?.status === 409 && !overwrite) {
        if (window.confirm(`${detail}\n\n¿Reemplazarla con los datos actuales?`)) await handleSaveDataset(true);
      } else {
        setToast({ type: "error", title: "No se guardó el producto", message: detail });
      }
    } finally {
      setDatasetSaving(false);
    }
  };

  const handleCsvDownload = async () => {
    setCsvDownloading(true);
    try {
      const res = await api.post("/product/csv-download", buildCsvRequest(), { timeout: 600000, responseType: "blob" });
      const url = URL.createObjectURL(res.data);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${(productCode || "").trim().toUpperCase()}_plus.csv`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setToast({ type: "error", title: "No se pudo descargar el CSV", message: err.message });
    } finally {
      setCsvDownloading(false);
    }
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

      const { filterRulesDict, cleanRulesDict } = buildRulesDicts();
      const scaleFactorsDict = {};
      Object.entries(profileMeta).forEach(([rep, meta]) => {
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
        enrichments,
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
      setRobotKey(`${d.product_code}|${productType}`);
      setToast({
        type: "success",
        title: "Código creado",
        message: `Robot ${d.product_code} (${productType.toUpperCase()}) listo para revisar. Todavía no se guardó.`,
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

  // ---- Flujo guiado de 4 pasos ----
  const clearBuild = () => {
    setAutoBuild(null);
    setNameSuggestions({});
    setCsvResult(null);
    setClientCmp(null);
    setDatasetSaved(null);
    setRobotKey("");
  };

  const resetConfig = () => {
    clearBuild();
    setProfileMeta({});
    setEnrichments([]);
    setCsvAliases({});
    setCsvOptions({});
    setCsvCurrency(null);
    setCsvSqlEdited(false);
    setUseCurrencyExchange(false);
    setDatasetName("");
  };

  const startNewProduct = () => {
    resetConfig();
    setSelectedReports([]);
    setSelectMappings({});
    setProductCode("");
    if (productType === "star") setProductType("python");
    setFlowMode("new");
    setAdvanced(false);
  };

  const guidedAddReport = (code) => {
    resetConfig();
    if (!selectedReports.length) {
      const m = code.match(/^D_([A-Z]{2})_(\d+)/); // D_BO_000000578_01 -> DB_BO_000578
      setProductCode(m ? `DB_${m[1]}_${m[2].slice(-6)}` : "");
    }
    addReport(code);
  };

  const guidedRename = (rep, src, value) => {
    const name = value.trim().toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[^a-z0-9_]+/g, "_").replace(/^_+|_+$/g, "");
    const pairs = selectMappings[rep] || [];
    const old = pairs.find((x) => x.src === src)?.dst;
    if (name === old) return name === value;
    if (!name || pairs.some((x) => x.dst === name)) {
      setToast({ type: "warning", title: "Nombre no válido", message: name ? `Ya hay otra columna llamada ${name}.` : "Escribe un nombre para la columna." });
      return false;
    }
    setSelectMappings((prev) => ({ ...prev, [rep]: pairs.map((x) => (x.src === src ? { ...x, dst: name } : x)) }));
    setBusinessColumns((prev) => prev.map((c) => (c.name === old ? { ...c, name } : c)));
    // El encabezado propuesto era para el nombre anterior: se arma de nuevo con el nuevo
    setCsvAliases((prev) => { const { [old]: _old, ...rest } = prev; return rest; });
    guidedToggleColumn(old, true); // si le puso nombre es porque la quiere en el producto
    return true;
  };

  const guidedToggleColumn = (name, visible) => setCsvOptions((prev) => {
    const rest = (prev.hidden || []).filter((h) => h !== name);
    return { ...prev, hidden: visible ? rest : [...rest, name] };
  });

  const guidedNames = () => {
    const sug = nameSuggestions[selectedReports[0]];
    if (!sug) return [];
    const samples = Object.fromEntries((sug.suggestions || []).map((x) => [x.src, x.samples || []]));
    return (selectMappings[selectedReports[0]] || []).filter((x) => x.dst)
      .map((x) => ({ ...x, samples: samples[x.src], hidden: (csvOptions.hidden || []).includes(x.dst) }));
  };

  // Si en opciones avanzadas se cambia algo, el resumen del paso 3 ya no corresponde
  const { product_code: _pc, product_name: _pn, ...deliveredConfig } = buildCsvRequest();
  const signature = JSON.stringify(deliveredConfig);
  useEffect(() => {
    if (autoBuild || csvResult) setBuiltSignature(signature);
  }, [autoBuild, csvResult]);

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

  const robotFiles = [];
  if (productType === "python" && sqlSkeleton) robotFiles.push({ path: `models/product/${productCode}/${productCode}.sql`, content: sqlSkeleton });
  if (productType !== "dbt") Object.entries(reportScripts).forEach(([rep, c]) => robotFiles.push({ path: `models/product/${productCode}/${rep}.py`, content: c }));
  if (productType === "dbt") {
    robotFiles.push({ path: `dbt/product/models/marts/${productCode}.sql`, content: dbtMartSql });
    robotFiles.push({ path: "dbt/product/models/schema.yml", content: schemaYmlSnippet, manual: true });
  }
  if (dagPy && saveDagOption) robotFiles.push({ path: `dags/${countryCode}/product/${productCode}.py`, content: dagPy });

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
              Producto
            </h1>
          </div>
          <p className="text-sm text-[#636363] mt-1">
            {advanced ? "Todo el detalle del producto, para ajustarlo a mano." : "Convierte un reporte migrado en el producto final, en 4 pasos."}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-[4px] border border-[#dcdcdc] bg-[#f7f7f7] p-0.5">
            <button
              type="button"
              onClick={startNewProduct}
              className={`px-3 py-1.5 text-xs font-semibold rounded-[3px] transition-colors ${
                flowMode === "new"
                  ? "bg-[#1a1a1a] text-white"
                  : "text-[#3d3d3d] hover:text-[#1a1a1a]"
              }`}
            >
              Crear nuevo
            </button>
            <button
              type="button"
              onClick={() => { setFlowMode("existing"); setAdvanced(true); }}
              className={`px-3 py-1.5 text-xs font-semibold rounded-[3px] transition-colors ${
                flowMode === "existing"
                  ? "bg-[#1a1a1a] text-white"
                  : "text-[#3d3d3d] hover:text-[#1a1a1a]"
              }`}
            >
              Abrir existente ({v2Products.length + v1Products.length})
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

      {!advanced && (
        <GuidedProduct
          availableReports={availableReports} loadingOverview={loadingOverview} selectedReports={selectedReports}
          onAddReport={guidedAddReport} onRemoveReport={(c) => { resetConfig(); removeReport(c); }}
          useExample={useExample} setUseExample={(v) => { setUseExample(v); resetConfig(); }}
          refDb={refDb} refDbTable={refDbTable} onChangeExample={(t) => { clearBuild(); setRefDbTable(t); }}
          refPg={refPg} setRefPg={setRefPg} refDbUploading={refDbUploading} onConnect={handleRefPgConnect}
          productType={productType} setProductType={setProductType} productCode={productCode} setProductCode={setProductCode}
          auxTables={auxTables} autoAuxTable={autoAuxTable} setAutoAuxTable={setAutoAuxTable}
          autoBuilding={autoBuilding} autoBuild={autoBuild} onBuild={handleAutoBuild} onChangeChoice={clearBuild}
          suggestingNames={suggestingNames} onSuggest={() => handleSuggestNames(selectedReports[0])}
          namePairs={guidedNames()} onToggleColumn={guidedToggleColumn}
          onRename={(src, v) => guidedRename(selectedReports[0], src, v)} onEditNames={() => { setCsvResult(null); setRobotKey(""); setDatasetSaved(null); }}
          csvLoading={csvLoading} csvResult={csvResult} onPreview={() => handleCsvPreview(false)}
          configChanged={Boolean(builtSignature) && builtSignature !== signature}
          csvDownloading={csvDownloading} onDownload={handleCsvDownload}
          datasetName={datasetName} setDatasetName={setDatasetName} datasetSaving={datasetSaving} datasetSaved={datasetSaved} onSaveDataset={() => handleSaveDataset()}
          generating={generating} onGenerate={handleGenerateArtifacts} robotFiles={robotFiles}
          robotReady={robotKey !== "" && robotKey === `${productCode.trim()}|${productType}`} onCopy={copyToClipboard}
          targetRepo={targetRepo} setTargetRepo={setTargetRepo} saveDag={saveDagOption} setSaveDag={setSaveDagOption}
          saving={saving} onSaveRobot={() => handleSaveToRepo(false)}
          onAdvanced={() => setAdvanced(true)}
        />
      )}

      {advanced && flowMode === "new" && (
        <button type="button" onClick={() => { setAdvanced(false); if (productType === "star") setProductType("python"); }}
          className="text-sm font-semibold text-[#024ad8]">← Volver a los 4 pasos</button>
      )}

      {advanced && (<>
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
            {PRODUCT_TYPES.filter((pt) => pt.id !== "star" || productType === "star").map((pt) => {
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

            {/* Tablas auxiliares de prueba: columnas que la migración no trae (ej. catálogo de estaciones) */}
            <div className="hp-card p-4 space-y-3">
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="text-sm font-bold text-[#1a1a1a]">Tabla auxiliar (enriquecer el producto)</h3>
                <span className="text-[11px] text-[#636363]">Se guarda en <code>{auxLocation || "DATA_DB_BO.data_aux_prod"}</code> (solo tablas <code>aux_*</code>): la migración no se modifica.</span>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <input type="file" accept=".xlsx,.xls,.xlsm,.csv" className="text-[11px]" disabled={auxBusy}
                  onChange={(e) => handleAuxInspect(e.target.files?.[0] || null)} />
                {auxInspect && (
                  <>
                    <input type="text" value={auxName} onChange={(e) => setAuxName(e.target.value)} placeholder="nombre (ej. SENAMHI AUX)" className="h-8 px-2 text-[11px] border border-[#dcdcdc] rounded-[4px] bg-white w-[170px] font-mono" />
                    <button type="button" disabled={auxBusy} onClick={handleAuxImport} className="hp-btn hp-btn-primary text-[11px] h-8 px-3">
                      <Save className="w-3.5 h-3.5" /><span>{auxBusy ? "Guardando..." : "Guardar como tabla auxiliar"}</span>
                    </button>
                  </>
                )}
              </div>
              {auxInspect && (
                <div className="space-y-1">
                  <div className="text-[11px] text-[#636363]">{auxInspect.rows} filas. Desmarca las columnas que NO quieres guardar (por ejemplo, datos personales):</div>
                  <div className="overflow-auto max-h-56 border border-[#e8e8e8] rounded bg-white">
                    <table className="w-full text-[10px]">
                      <thead className="sticky top-0 bg-[#f7f7f7]"><tr><th className="p-1 text-left">Guardar</th><th className="p-1 text-left">Columna</th><th className="p-1 text-left">Con dato</th><th className="p-1 text-left">Distintos</th><th className="p-1 text-left">Ejemplos</th></tr></thead>
                      <tbody>
                        {auxInspect.columns.map((c) => (
                          <tr key={c.column} className="border-t border-[#f0f0f0]">
                            <td className="p-1"><input type="checkbox" checked={!auxExclude[c.column]} onChange={(e) => setAuxExclude({ ...auxExclude, [c.column]: !e.target.checked })} /></td>
                            <td className="p-1 font-mono">{c.column}</td><td className="p-1">{c.filled}</td><td className="p-1">{c.distinct}</td>
                            <td className="p-1 font-mono">{c.examples.join(" · ")}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
              {auxTables.length > 0 && (() => {
                const d = enrichDraft;
                const at = auxTables.find((t) => t.name === d.table);
                return (
                  <div className="space-y-2 p-2.5 rounded-[6px] border border-[#e8e8e8] bg-[#fafafa]">
                    <div className="flex flex-wrap items-center gap-2">
                      <div className="text-[11px] font-semibold">Cruce con el producto</div>
                      <button type="button" disabled={auxSuggesting} onClick={handleAuxAutoConfig} className="hp-btn hp-btn-primary text-[11px] h-8 px-3">
                        <Sparkles className="w-3.5 h-3.5" /><span>{auxSuggesting ? "Analizando..." : "Configurar automáticamente"}</span>
                      </button>
                      <span className="text-[10px] text-[#636363]">{refDb && refDbTable ? `Usa la referencia ${refDbTable} para elegir columnas y encabezados.` : "Conecta la base de referencia para que también elija las columnas."}</span>
                    </div>
                    {auxSuggest && (
                      <div className="text-[11px] p-2 rounded border border-[#c9e0fc] bg-[#f4f8ff] space-y-0.5">
                        {(auxSuggest.notes || []).map((n, i) => <div key={i}>• {n}</div>)}
                        {(auxSuggest.doubtful || []).length > 0 && (
                          <div className="pt-1">
                            <div className="font-semibold">Sin cruce seguro (revisa; "usar" agrega la equivalencia y luego Guardar cruce):</div>
                            {auxSuggest.doubtful.map((x) => (
                              <div key={x.value} className="font-mono flex flex-wrap items-center gap-2">
                                <span>{x.value}</span>
                                {x.candidate ? (
                                  <>
                                    <span className="text-[#636363]">¿{x.candidate}? ({Math.round(x.ratio * 100)}%)</span>
                                    <button type="button" className="underline" onClick={() => setEnrichDraft({ ...enrichDraft,
                                      aliasesText: [enrichDraft.aliasesText, `${x.value} => ${x.candidate}`].filter(Boolean).join("\n") })}>usar</button>
                                  </>
                                ) : <span className="text-[#636363]">sin parecido en la tabla auxiliar</span>}
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                    <div className="flex flex-wrap items-center gap-2 text-[11px]">
                      <select value={d.table} onChange={(e) => setEnrichDraft({ ...emptyEnrich, ...(enrichments.find((x) => x.table === e.target.value) || {}), table: e.target.value })} className="h-8 px-2 text-[11px] border border-[#dcdcdc] rounded-[4px] bg-white">
                        <option value="">Tabla auxiliar…</option>
                        {auxTables.map((t) => <option key={t.name} value={t.name}>{t.name} ({t.rows} filas)</option>)}
                      </select>
                      <span>cruzar la columna del producto</span>
                      <select value={d.df_key} onChange={(e) => setEnrichDraft({ ...d, df_key: e.target.value })} className="h-8 px-2 text-[11px] border border-[#dcdcdc] rounded-[4px] bg-white">
                        <option value="">…</option>
                        {businessColumns.filter((c) => c.name?.trim()).map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}
                      </select>
                      <span>con</span>
                      <select value={d.aux_key} onChange={(e) => setEnrichDraft({ ...d, aux_key: e.target.value })} className="h-8 px-2 text-[11px] border border-[#dcdcdc] rounded-[4px] bg-white" disabled={!at}>
                        <option value="">…</option>
                        {(at?.columns || []).map((c) => <option key={c} value={c}>{c}</option>)}
                      </select>
                      <label className="flex items-center gap-1"><input type="checkbox" checked={d.use_aux_name} onChange={(e) => setEnrichDraft({ ...d, use_aux_name: e.target.checked })} /> publicar el nombre como está en la tabla auxiliar</label>
                      <label className="flex items-center gap-1">vacío =<input type="text" value={d.empty_value} onChange={(e) => setEnrichDraft({ ...d, empty_value: e.target.value, empty_values: {} })} className="h-8 px-2 text-[11px] border border-[#dcdcdc] rounded-[4px] bg-white w-[60px]" /></label>
                    </div>
                    {at && (
                      <div className="overflow-auto max-h-64 border border-[#e8e8e8] rounded bg-white">
                        <table className="w-full text-[10px]">
                          <thead className="sticky top-0 bg-[#f7f7f7]"><tr><th className="p-1 text-left">Columna auxiliar</th><th className="p-1 text-left">Nombre en el producto (vacío = no agregar)</th><th className="p-1 text-left">Encabezado en el CSV</th></tr></thead>
                          <tbody>
                            {at.columns.filter((c) => c !== d.aux_key).map((c) => (
                              <tr key={c} className="border-t border-[#f0f0f0]">
                                <td className="p-1 font-mono">{c}</td>
                                <td className="p-1"><input type="text" value={d.columns[c] || ""} placeholder="ej. departamento"
                                  onChange={(e) => setEnrichDraft({ ...d, columns: { ...d.columns, [c]: e.target.value.replace(/[^A-Za-z0-9_]/g, "_").toLowerCase() } })} className="h-8 px-2 text-[11px] border border-[#dcdcdc] rounded-[4px] bg-white w-full font-mono" /></td>
                                <td className="p-1"><input type="text" value={d.aliasesCsv?.[c] || ""} placeholder="ej. Departamento"
                                  onChange={(e) => setEnrichDraft({ ...d, aliasesCsv: { ...(d.aliasesCsv || {}), [c]: e.target.value } })} className="h-8 px-2 text-[11px] border border-[#dcdcdc] rounded-[4px] bg-white w-full" /></td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                    <div className="text-[11px]">Equivalencias manuales (una por línea: <code>nombre en la migración =&gt; nombre en la tabla auxiliar</code>):</div>
                    <textarea value={d.aliasesText} onChange={(e) => setEnrichDraft({ ...d, aliasesText: e.target.value })} rows={3}
                      className="w-full p-2 text-[11px] font-mono border border-[#dcdcdc] rounded-[4px] bg-white" placeholder="Corralmayu_m (Gprs) => Corralmayu_M (GPRS)" />
                    <div className="flex flex-wrap items-center gap-2">
                      <button type="button" onClick={() => handleSaveEnrichment()} className="hp-btn hp-btn-ink text-[11px] h-8 px-3"><Check className="w-3.5 h-3.5" /><span>Guardar cruce</span></button>
                      {enrichments.map((e) => (
                        <span key={`${e.table}-${e.df_key}`} className="inline-flex items-center gap-1 text-[10px] px-2 py-1 rounded border border-[#c9e0fc] bg-[#f4f8ff]">
                          <button type="button" className="underline" onClick={() => setEnrichDraft({ ...emptyEnrich, ...e })}>{e.table}: {e.df_key} ↔ {e.aux_key} (+{Object.keys(e.columns).length})</button>
                          <button type="button" title="Quitar cruce" onClick={() => saveEnrichments(enrichments.filter((x) => x !== e))}><Trash2 className="w-3 h-3" /></button>
                        </span>
                      ))}
                    </div>
                    {(() => {
                      const full = clientCmp?.reference_info?.enrichment;
                      const st = full || csvResult?.preview?.enrichment;
                      if (!st) return null;
                      return Object.entries(st).map(([rep, list]) => (list || []).map((x, i) => (
                        <div key={`${rep}-${i}`} className={`text-[11px] p-2 rounded border ${x.error || x.sin_cruce ? "border-[#f3d9a4] bg-[#fff8e8] text-[#7a4b00]" : "border-[#b7e1c1] bg-[#f1faf3] text-[#1e6b34]"}`}>
                          <strong>{rep}</strong> · {x.table}{full ? "" : " (solo la muestra de la vista previa)"}: {x.error ? x.error : `${x.keys} valores de ${x.df_key}: ${x.exacto} exactos, ${x.normalizado} normalizados, ${x.equivalencia} por equivalencia, ${x.sin_cruce} sin cruce (${x.rows_without_match} filas quedan vacías).`}
                          {(x.unmatched || []).length > 0 && <div className="font-mono mt-1">Sin cruce: {x.unmatched.join(" · ")}</div>}
                        </div>
                      )));
                    })()}
                  </div>
                );
              })()}
            </div>

            {/* Comparación con el CSV que recibe el cliente */}
            <div className="hp-card p-4 space-y-3">
              <div className="flex flex-wrap items-center gap-3">
                <h3 className="text-sm font-bold text-[#1a1a1a]">Comparar con la muestra de Analyze (CSV o Excel)</h3>
                <input type="file" accept=".csv,text/csv,.xlsx,.xls" className="text-[11px]"
                  onChange={(e) => { setClientCsvFile(e.target.files?.[0] || null); setClientCmp(null); }} />
                <button type="button" disabled={clientCmpLoading || !clientCsvFile} onClick={() => handleClientCompare({}, "file")}
                  className="hp-btn hp-btn-primary text-[11px] h-8 px-3">
                  <Search className="w-3.5 h-3.5" />
                  <span>{clientCmpLoading ? "Comparando..." : "Comparar con la muestra"}</span>
                </button>
                <button type="button" disabled={clientCmpLoading} onClick={() => handleClientCompare({}, "core")}
                  className="hp-btn hp-btn-ink text-[11px] h-8 px-3" title="Sin archivo: usa lo publicado en DB_DATA_CORE para el cubo del reporte">
                  <Database className="w-3.5 h-3.5" />
                  <span>Comparar con DB_DATA_CORE</span>
                </button>
              </div>
              {/* Base SQLite de referencia: el producto final que debemos lograr (la migración es la materia prima) */}
              <div className="space-y-2 p-3 rounded-[6px] border border-[#c9e0fc] bg-[#f8fbff]">
                <div className="text-[11px] font-semibold text-[#0e3191]">
                  Producto final a lograr (base de referencia) <span className="font-normal text-[#636363]">· solo lectura · su tabla es una muestra: manda en columnas (nombre, orden y tipo) y en los valores de las filas que trae</span>
                </div>
                <div className="flex items-center gap-1 text-[11px]">
                  {[["postgres", "PostgreSQL"], ["sqlite", "SQLite"]].map(([k, label]) => (
                    <button key={k} type="button" onClick={() => setRefDbKind(k)}
                      className={`px-2.5 h-7 rounded-[4px] border ${refDbKind === k ? "border-[#024ad8] bg-[#024ad8] text-white" : "border-[#dcdcdc] bg-white text-[#1a1a1a]"}`}>
                      {label}
                    </button>
                  ))}
                </div>
                {refDbKind === "postgres" ? (
                  <div className="flex flex-wrap items-center gap-2">
                    <input type="text" value={refPg.host} onChange={(e) => setRefPg({ ...refPg, host: e.target.value })} placeholder="host" className="h-8 px-2 text-[11px] border border-[#dcdcdc] rounded-[4px] bg-white w-[130px] font-mono" />
                    <input type="number" value={refPg.port} onChange={(e) => setRefPg({ ...refPg, port: e.target.value })} placeholder="puerto" className="h-8 px-2 text-[11px] border border-[#dcdcdc] rounded-[4px] bg-white w-[80px] font-mono" />
                    <input type="text" value={refPg.database} onChange={(e) => setRefPg({ ...refPg, database: e.target.value })} placeholder="base de datos" className="h-8 px-2 text-[11px] border border-[#dcdcdc] rounded-[4px] bg-white w-[150px] font-mono" />
                    <input type="text" value={refPg.schema_name} onChange={(e) => setRefPg({ ...refPg, schema_name: e.target.value })} placeholder="esquema (vacío = todos)" className="h-8 px-2 text-[11px] border border-[#dcdcdc] rounded-[4px] bg-white w-[110px] font-mono" />
                    <input type="text" value={refPg.user} onChange={(e) => setRefPg({ ...refPg, user: e.target.value })} placeholder="usuario" autoComplete="off" className="h-8 px-2 text-[11px] border border-[#dcdcdc] rounded-[4px] bg-white w-[120px] font-mono" />
                    <input type="password" value={refPg.password} onChange={(e) => setRefPg({ ...refPg, password: e.target.value })}
                      onKeyDown={(e) => { if (e.key === "Enter") handleRefPgConnect(); }}
                      placeholder="contraseña (vacía = REF_DB_PASS)" autoComplete="new-password" className="h-8 px-2 text-[11px] border border-[#dcdcdc] rounded-[4px] bg-white w-[190px]" />
                    <button type="button" disabled={refDbUploading} onClick={handleRefPgConnect} className="hp-btn hp-btn-ink text-[11px] h-8 px-3">
                      <Database className="w-3.5 h-3.5" />
                      <span>{refDbUploading ? "Conectando..." : "Conectar"}</span>
                    </button>
                    <span className="w-full text-[10px] text-[#636363]">Solo lectura. La contraseña no se guarda en disco: queda en memoria del servidor (si se reinicia, escríbela de nuevo o ponla en <code>REF_DB_PASS</code> del .env).</span>
                  </div>
                ) : (
                <div className="flex flex-wrap items-center gap-2">
                  <input type="text" value={refDbPath} onChange={(e) => setRefDbPath(e.target.value)}
                    onKeyDown={(e) => { if (e.key === "Enter") handleRefDbConnect(); }}
                    placeholder="Ruta en el servidor, ej. E:\datos\producto_final.sqlite (con Docker: output/...)"
                    className="h-8 px-2 text-[11px] border border-[#dcdcdc] rounded-[4px] bg-white flex-1 min-w-[280px] font-mono" />
                  <button type="button" disabled={refDbUploading} onClick={handleRefDbConnect} className="hp-btn hp-btn-ink text-[11px] h-8 px-3">
                    <Database className="w-3.5 h-3.5" />
                    <span>{refDbUploading ? "Conectando..." : "Conectar"}</span>
                  </button>
                  <span className="text-[11px] text-[#636363]">o subir:</span>
                  <input type="file" accept=".sqlite,.sqlite3,.db,.db3" className="text-[11px] max-w-[200px]" disabled={refDbUploading}
                    onChange={(e) => handleRefDbUpload(e.target.files?.[0] || null)} />
                </div>
                )}
                {refDb && (
                  <>
                    <div className="text-[10px] text-[#636363]">
                      Conectada: <code>{refDb.path}</code>{refDb.size_mb != null ? ` · ${refDb.size_mb} MB` : ""} · {refDb.tables.length} tabla(s)
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <select value={refDbTable} onChange={(e) => { setRefDbTable(e.target.value); setClientCmp(null); setRefDbView(null); }}
                        className="h-8 px-2 text-[11px] border border-[#dcdcdc] rounded-[4px] bg-white max-w-[360px]">
                        <option value="">Elige la tabla del producto final…</option>
                        {refDb.tables.map((t) => (
                          <option key={t.name} value={t.name}>{t.name} ({t.rows_estimated ? "~" : ""}{t.rows ?? "?"} filas · {t.columns.length} columnas)</option>
                        ))}
                      </select>
                      <button type="button" disabled={!refDbTable || refDbViewLoading}
                        onClick={() => (refDbView?.table === refDbTable ? setRefDbView(null) : loadRefDbView())}
                        className="hp-btn text-[11px] h-8 px-3 border border-[#dcdcdc] bg-white">
                        <Eye className="w-3.5 h-3.5" />
                        <span>{refDbViewLoading ? "Leyendo..." : refDbView?.table === refDbTable ? "Ocultar tabla" : "Ver tabla"}</span>
                      </button>
                      <select value={refDbLevel} onChange={(e) => { setRefDbLevel(e.target.value); setClientCmp(null); }}
                        className="h-8 px-2 text-[11px] border border-[#dcdcdc] rounded-[4px] bg-white"
                        title="Con qué se compara la tabla: el CSV que recibe el cliente o la tabla del producto (database.<código>)">
                        <option value="auto">Comparar con: detectar por columnas</option>
                        <option value="csv">Comparar con: CSV plus del producto</option>
                        <option value="tabla">Comparar con: tabla del producto</option>
                      </select>
                      <label className="flex items-center gap-1 text-[11px] text-[#636363]" title="Filas de la referencia que se comparan: las más recientes por fecha">
                        Máx. filas
                        <input type="number" min={100} step={10000} value={refDbMaxRows} onChange={(e) => setRefDbMaxRows(e.target.value)} className="h-8 px-2 text-[11px] border border-[#dcdcdc] rounded-[4px] bg-white w-[90px]" />
                      </label>
                      <label className="flex items-center gap-1 text-[11px] text-[#636363]" title="Opcional: solo ese tramo de la referencia (columna Fecha/tiempo)">
                        Desde
                        <input type="date" value={refDbFrom} onChange={(e) => setRefDbFrom(e.target.value)} className="h-8 px-2 text-[11px] border border-[#dcdcdc] rounded-[4px] bg-white" />
                      </label>
                      <label className="flex items-center gap-1 text-[11px] text-[#636363]">
                        Hasta
                        <input type="date" value={refDbTo} onChange={(e) => setRefDbTo(e.target.value)} className="h-8 px-2 text-[11px] border border-[#dcdcdc] rounded-[4px] bg-white" />
                      </label>
                      <button type="button" disabled={clientCmpLoading || !refDbTable} onClick={() => handleClientCompare({}, "sqlite")}
                        className="hp-btn hp-btn-primary text-[11px] h-8 px-3">
                        <Search className="w-3.5 h-3.5" />
                        <span>{clientCmpLoading ? "Comparando..." : "Comparar con el producto final"}</span>
                      </button>
                    </div>
                  </>
                )}
                {refDbView && refDbView.table === refDbTable && (
                  <div className="space-y-2">
                    <div className="overflow-auto border border-[#e8e8e8] rounded bg-white">
                      <table className="w-full text-[10px]">
                        <thead className="bg-[#f7f7f7]">
                          <tr>
                            <th className="text-left p-1">#</th><th className="text-left p-1">Columna</th>
                            <th className="text-left p-1">Tipo (por los datos)</th><th className="text-left p-1">Tipo declarado</th>
                            <th className="text-left p-1">Vacíos</th><th className="text-left p-1">Distintos</th><th className="text-left p-1">Ejemplos</th>
                          </tr>
                        </thead>
                        <tbody>
                          {refDbView.profile.map((p, i) => (
                            <tr key={p.column} className="border-t border-[#f0f0f0]">
                              <td className="p-1 text-[#636363]">{i + 1}</td><td className="p-1 font-mono font-semibold">{p.column}</td>
                              <td className="p-1">{p.kind}</td><td className="p-1 text-[#636363]">{p.declared_type || "-"}</td>
                              <td className="p-1">{p.empty}</td><td className="p-1">{p.distinct}</td>
                              <td className="p-1 font-mono">{p.examples.join(" · ")}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    <div className="overflow-auto max-h-72 border border-[#e8e8e8] rounded bg-white">
                      <table className="text-[10px] whitespace-nowrap">
                        <thead className="sticky top-0 bg-[#f7f7f7]">
                          <tr>{refDbView.columns.map((c) => <th key={c} className="text-left p-1 font-mono">{c}</th>)}</tr>
                        </thead>
                        <tbody>
                          {refDbView.rows.map((r, i) => (
                            <tr key={i} className="border-t border-[#f0f0f0]">
                              {refDbView.columns.map((c) => <td key={c} className="p-1 font-mono">{r[c]}</td>)}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    <div className="flex items-center gap-2 text-[10px] text-[#636363]">
                      <span>Filas {refDbView.total_rows ? refDbView.offset + 1 : 0}–{refDbView.offset + refDbView.rows.length} de {refDbView.total_rows ?? "?"}</span>
                      <button type="button" disabled={refDbViewLoading || refDbView.offset === 0}
                        onClick={() => loadRefDbView(refDbTable, Math.max(0, refDbView.offset - refDbView.limit))}
                        className="hp-btn text-[10px] h-6 px-2 border border-[#dcdcdc] bg-white">Anterior</button>
                      <button type="button" disabled={refDbViewLoading || refDbView.offset + refDbView.rows.length >= (refDbView.total_rows || 0)}
                        onClick={() => loadRefDbView(refDbTable, refDbView.offset + refDbView.limit)}
                        className="hp-btn text-[10px] h-6 px-2 border border-[#dcdcdc] bg-white">Siguiente</button>
                    </div>
                  </div>
                )}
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
                const refLabel = c.reference === "sqlite" ? "la base de referencia" : "Analyze";
                return (
                  <div className="space-y-3 text-[11px]">
                    <div className="font-semibold">
                      Referencia: {c.reference === "db_data_core"
                        ? `DB_DATA_CORE · ${c.reference_info?.cube} · dataset ${c.reference_info?.dataset_id} (${c.reference_info?.name})`
                        : c.reference === "sqlite"
                          ? `Base de referencia · ${c.reference_info?.file} · tabla ${c.reference_info?.table} (muestra de ${c.reference_info?.rows} filas${c.reference_info?.sample_info?.span ? `, ${c.reference_info.sample_info.span.join(" a ")}` : ""}) · comparada con ${c.reference_info?.level === "tabla" ? "la tabla del producto" : "el CSV plus"}${c.reference_info?.level !== c.reference_info?.detected_level ? "" : " (detectado)"} · nuestro: ${c.reference_info?.ours_source}`
                          : `Muestra de Analyze · ${c.client_file || ""}`}
                    </div>
                    {c.column_structure && (() => {
                      const cs = c.column_structure;
                      const tone = { ok: "text-[#1e6b34]", falta: "text-[#a50e0e]", nombre: "text-[#7a4b00]", orden: "text-[#7a4b00]", tipo: "text-[#a50e0e]" };
                      return (
                        <div className={`p-3 rounded border space-y-1.5 ${cs.identical ? "border-[#b7e1c1] bg-[#f1faf3]" : "border-[#f2b8b5] bg-[#fdf3f2]"}`}>
                          <div className={`text-sm font-bold ${cs.identical ? "text-[#1e6b34]" : "text-[#a50e0e]"}`}>
                            {cs.identical ? "Mismas columnas que el producto final" : `Columnas: ${cs.matched} de ${cs.ref_count} iguales al producto final`}
                            <span className="font-normal text-[11px] text-[#636363]"> (nombre, posición y tipo · muestra de {c.reference_info?.rows} filas; nuestro producto tiene {c.reference_info?.our_rows})</span>
                          </div>
                          <div className="overflow-auto border border-[#e8e8e8] rounded bg-white">
                            <table className="w-full text-[10px]">
                              <thead className="bg-[#f7f7f7]">
                                <tr><th className="text-left p-1">#</th><th className="text-left p-1">Producto final</th><th className="text-left p-1">Nuestro</th>
                                  <th className="text-left p-1">Tipo final / nuestro</th><th className="text-left p-1">Estado</th><th className="text-left p-1">Ejemplos final · nuestro</th></tr>
                              </thead>
                              <tbody>
                                {cs.columns.map((r) => (
                                  <tr key={r.position} className="border-t border-[#f0f0f0] align-top">
                                    <td className="p-1 text-[#636363]">{r.position}</td>
                                    <td className="p-1 font-mono font-semibold">{r.column}</td>
                                    <td className="p-1 font-mono">{r.ours || "—"}</td>
                                    <td className="p-1">{r.ref_kind} / {r.our_kind || "—"}</td>
                                    <td className={`p-1 font-semibold ${tone[r.status] || ""}`}>{r.status === "ok" ? "✓" : r.status}{r.notes.length ? <div className="font-normal">{r.notes.join(" ")}</div> : null}</td>
                                    <td className="p-1 font-mono">{r.ref_examples.join(" · ")}<div className="text-[#636363]">{r.our_examples.join(" · ")}</div></td>
                                  </tr>
                                ))}
                                {cs.extra.map((x) => (
                                  <tr key={`extra-${x}`} className="border-t border-[#f0f0f0]">
                                    <td className="p-1">+</td><td className="p-1">—</td><td className="p-1 font-mono">{x}</td><td className="p-1"></td>
                                    <td className="p-1 font-semibold text-[#a50e0e]">sobra<div className="font-normal">No está en el producto final.</div></td><td className="p-1"></td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        </div>
                      );
                    })()}
                    {c.reference_info?.timings && (
                      <div className="text-[10px] text-[#636363]">
                        Tiempos: {Object.entries(c.reference_info.timings).map(([k, v]) => `${k} ${v} s`).join(" · ")}
                      </div>
                    )}
                    {(c.reference_info?.notes || []).map((n, i) => (
                      <div key={i} className="p-2 rounded border border-[#f3d9a4] bg-[#fff8e8] text-[#7a4b00]">{n}</div>
                    ))}
                    {idn && (
                      <div className={`p-3 rounded border space-y-1.5 ${idn.structure_identical ? "border-[#b7e1c1] bg-[#f1faf3]" : "border-[#f2b8b5] bg-[#fdf3f2]"}`}>
                        <div className={`text-sm font-bold ${idn.structure_identical ? "text-[#1e6b34]" : "text-[#a50e0e]"}`}>
                          {idn.structure_identical ? `Estructura IDÉNTICA a ${refLabel}` : `La estructura NO es idéntica a ${refLabel}`}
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
                                  <th className="text-left p-1">Nuestro</th><th className="text-left p-1">{c.reference === "sqlite" ? "Referencia" : "Analyze"}</th></tr>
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
                      <div className="p-2 rounded border border-[#b7e1c1] bg-[#f1faf3] text-[#1e6b34] font-semibold">Sin diferencias: la salida es idéntica a {c.reference === "sqlite" ? "la tabla de la base de referencia" : "la muestra de Analyze"}.</div>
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
      </>)}
    </div>
  );
}
export default ProductView;

