import React, { useState, useEffect } from "react";
import {
  Activity,
  RefreshCw,
  Search,
  Sparkles,
  CheckCircle2,
  AlertTriangle,
  Database,
  Code2,
  MessageSquare,
  ShieldCheck,
  Play,
  Save,
  ExternalLink,
  Terminal,
  Server,
  Trash2,
  Rocket,
} from "lucide-react";
import { api } from "../services/api";
import { Badge } from "../components/ui/Badge";
import { Toast } from "../components/ui/Toast";
import { ConfirmModal } from "../components/ui/ConfirmModal";
import { TerminalLogs } from "../components/ui/TerminalLogs";

const SEVERITY_BADGE = {
  false_positive: { label: "Falso Positivo (A)", cls: "bg-slate-100 text-slate-700 border-slate-300" },
  metadata_fix: { label: "Metadata / BD / SQLite (B)", cls: "bg-amber-50 text-amber-800 border-amber-300" },
  code_fix: { label: "Parche de Código (C)", cls: "bg-blue-50 text-[#024ad8] border-blue-300" },
  manual_review: { label: "Revisión Manual", cls: "bg-rose-50 text-rose-800 border-rose-300" },
};

export function MonitorView({ externalLogs = [], onClearLogs }) {
  const [toast, setToast] = useState(null);
  const [projectSlug, setProjectSlug] = useState("airflow-dags-maintenance-hub");
  const [statusFilter, setStatusFilter] = useState("New");
  const [searchQuery, setSearchQuery] = useState("");
  const [statuses, setStatuses] = useState([]);
  const [tickets, setTickets] = useState([]);
  const [loadingTickets, setLoadingTickets] = useState(false);

  const [selectedRef, setSelectedRef] = useState(null);
  const [ticketDetail, setTicketDetail] = useState(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [extraLogs, setExtraLogs] = useState("");

  const [analyzing, setAnalyzing] = useState(false);
  const [autoResolving, setAutoResolving] = useState(false);
  const [aiResult, setAiResult] = useState(null);

  // Campos editables por el revisor humano antes de aprobar ejecución
  const [editableSql, setEditableSql] = useState("");
  const [editableCode, setEditableCode] = useState("");
  const [editableComment, setEditableComment] = useState("");
  const [targetTaigaStatusId, setTargetTaigaStatusId] = useState("");

  // Campos para reparación SQLite / Anomalías / DAG (Categoría B / Re-disparo)
  const [editableColsReview, setEditableColsReview] = useState("");
  const [editableDropCols, setEditableDropCols] = useState("");
  const [editableSqliteTargets, setEditableSqliteTargets] = useState("");
  const [editableAnomalyPaths, setEditableAnomalyPaths] = useState("");
  const [editableDagId, setEditableDagId] = useState("");
  const [editableDagConf, setEditableDagConf] = useState("{}");

  const [verifyReport, setVerifyReport] = useState(null);
  const [verifying, setVerifying] = useState(false);

  const [executing, setExecuting] = useState(false);
  const [confirmModal, setConfirmModal] = useState({
    isOpen: false,
    action: null,
    title: "",
    message: "",
    variant: "warning",
  });

  useEffect(() => {
    loadTickets();
  }, []);

  const loadTickets = async (slugOverride, statusOverride) => {
    setLoadingTickets(true);
    try {
      const slug = slugOverride ?? projectSlug;
      const st = statusOverride ?? statusFilter;
      const res = await api.get("/monitor/tickets", {
        params: { project_slug: slug, status: st },
      });
      setTickets(res.data?.tickets || []);
      setStatuses(res.data?.statuses || []);
      const doneSt = (res.data?.statuses || []).find((s) =>
        (s.name || "").toLowerCase().includes("done")
      );
      if (doneSt) setTargetTaigaStatusId(String(doneSt.id));
    } catch (err) {
      setToast({
        type: "error",
        title: "Error conectando a Taiga",
        message: err.response?.data?.detail || err.message,
      });
    } finally {
      setLoadingTickets(false);
    }
  };

  const selectTicket = async (ref) => {
    setSelectedRef(ref);
    setAiResult(null);
    setVerifyReport(null);
    setEditableSql("");
    setEditableCode("");
    setEditableComment("");
    setEditableColsReview("");
    setEditableDropCols("");
    setEditableSqliteTargets("");
    setEditableAnomalyPaths("");
    setEditableDagId("");
    setEditableDagConf("{}");
    setLoadingDetail(true);
    try {
      const res = await api.get(`/monitor/tickets/${ref}`, {
        params: { project_slug: projectSlug },
      });
      setTicketDetail(res.data);
    } catch (err) {
      setToast({
        type: "error",
        title: "Error cargando detalle",
        message: err.response?.data?.detail || err.message,
      });
    } finally {
      setLoadingDetail(false);
    }
  };

  const handleAnalyze = async () => {
    if (!selectedRef) return;
    setAnalyzing(true);
    setAiResult(null);
    try {
      const res = await api.post("/monitor/analyze", {
        ref: selectedRef,
        project_slug: projectSlug,
        extra_logs: extraLogs,
      });
      setAiResult(res.data);
      const a = res.data?.analysis || {};
      setEditableSql((a.sql_commands || []).join("\n"));
      setEditableCode(a.code_patch || "");
      setEditableComment(a.taiga_comment || "");
      setEditableColsReview((a.sqlite_columns_to_review || []).join(", "));
      setEditableDropCols((a.sqlite_drop_columns || []).join(", "));
      setEditableSqliteTargets((a.sqlite_targets || []).join("\n"));
      setEditableAnomalyPaths((a.anomaly_cleanup_paths || []).join("\n"));
      setEditableDagId(a.dag_trigger?.dag_id || ticketDetail?.ticket?.dag_id || "");
      setEditableDagConf(JSON.stringify(a.dag_trigger?.conf || {}, null, 2));
      setToast({
        type: "success",
        title: "Análisis completado",
        message: `Clasificado como [${a.category}] ${a.category_label || ""}`,
      });
    } catch (err) {
      setToast({
        type: "error",
        title: "Error en análisis IA",
        message: err.response?.data?.detail || err.message,
      });
    } finally {
      setAnalyzing(false);
    }
  };

  const handleAutoResolve = async () => {
    if (!selectedRef) return;
    setAutoResolving(true);
    try {
      const payload = {
        ref: selectedRef,
        project_slug: projectSlug,
        extra_logs: extraLogs,
        auto_close_taiga: true,
      };
      if (aiResult?.analysis) {
        let parsedConf = aiResult.analysis.dag_trigger?.conf || {};
        try {
          parsedConf = JSON.parse(editableDagConf || "{}");
        } catch {}
        payload.analysis = {
          ...aiResult.analysis,
          sqlite_columns_to_review: editableColsReview.split(",").map((s) => s.trim()).filter(Boolean),
          sqlite_drop_columns: editableDropCols.split(",").map((s) => s.trim()).filter(Boolean),
          sqlite_targets: editableSqliteTargets.split("\n").map((s) => s.trim()).filter(Boolean),
          anomaly_cleanup_paths: editableAnomalyPaths.split("\n").map((s) => s.trim()).filter(Boolean),
          sql_commands: editableSql.split(";").map((s) => s.trim()).filter(Boolean).map((s) => `${s};`),
          code_patch: editableCode,
          dag_trigger: { dag_id: editableDagId.trim(), conf: parsedConf },
          taiga_comment: editableComment,
        };
      }
      const res = await api.post("/monitor/auto-resolve", payload);
      const a = res.data?.analysis || {};
      setAiResult((prev) => prev || { success: true, model_used: "auto-resolve", analysis: a });
      setEditableSql((a.sql_commands || []).join("\n"));
      setEditableCode(a.code_patch || "");
      setEditableComment(a.taiga_comment || "");
      setEditableColsReview((a.sqlite_columns_to_review || []).join(", "));
      setEditableDropCols((a.sqlite_drop_columns || []).join(", "));
      setEditableSqliteTargets((a.sqlite_targets || []).join("\n"));
      setEditableAnomalyPaths((a.anomaly_cleanup_paths || []).join("\n"));
      setEditableDagId(a.dag_trigger?.dag_id || ticketDetail?.ticket?.dag_id || "");
      setEditableDagConf(JSON.stringify(a.dag_trigger?.conf || {}, null, 2));
      if (res.data?.verification) setVerifyReport(res.data.verification);
      setToast({
        type: "success",
        title: "Auto-resolución ejecutada",
        message: `Pasos ejecutados: ${(res.data?.steps_executed || []).map((s) => s.step).join(" → ") || "ninguno"}`,
      });
    } catch (err) {
      setToast({
        type: "error",
        title: "Error en auto-resolución",
        message: err.response?.data?.detail || err.message,
      });
    } finally {
      setAutoResolving(false);
    }
  };

  const handleVerifySurfaces = async () => {
    const code = aiResult?.analysis?.robot_code || ticketDetail?.ticket?.robot_code;
    const country = ticketDetail?.ticket?.country || "BO";
    if (!code) return;
    setVerifying(true);
    try {
      const res = await api.get("/monitor/verify", { params: { robot_code: code, country } });
      setVerifyReport(res.data);
    } catch (err) {
      setToast({
        type: "error",
        title: "Error verificando superficies",
        message: err.response?.data?.detail || err.message,
      });
    } finally {
      setVerifying(false);
    }
  };

  const requestExecute = (action) => {
    const configs = {
      run_sql: {
        title: "Confirmar ejecución SQL en platform_db",
        message: "Se ejecutarán las sentencias SQL revisadas en una transacción en platform_db. ¿Confirmas?",
        variant: "warning",
      },
      fix_sqlite_and_clean: {
        title: "Confirmar actualización de SQLites y limpieza",
        message:
          "Se actualizará columns_to_review en los SQLites remotos/locales y se eliminarán las carpetas de anomalía listadas. ¿Confirmas?",
        variant: "warning",
      },
      trigger_dag: {
        title: `Confirmar re-disparo de DAG (${editableDagId})`,
        message: "Se disparará el DAG en el servidor Airflow remoto vía SSH. ¿Confirmas?",
        variant: "primary",
      },
      save_code: {
        title: "Guardar parche de código en repositorio V2",
        message: "Se creará un respaldo (.bak) y se sobrescribirá el archivo local del robot. ¿Continuar?",
        variant: "primary",
      },
      update_taiga: {
        title: "Actualizar ticket en Taiga",
        message: `Se publicará el comentario y/o cambiará el estado del ticket #${selectedRef} en Taiga.`,
        variant: "success",
      },
    };
    setConfirmModal({ isOpen: true, action, ...(configs[action] || {}) });
  };

  const confirmExecute = async () => {
    const action = confirmModal.action;
    setExecuting(true);
    try {
      const a = aiResult?.analysis || {};
      let parsedConf = {};
      if (action === "trigger_dag") {
        try {
          parsedConf = JSON.parse(editableDagConf || "{}");
        } catch {
          throw new Error("El JSON de --conf del DAG no es válido.");
        }
      }

      const payload = {
        action,
        ref: selectedRef,
        project_slug: projectSlug,
        robot_code: a.robot_code || ticketDetail?.ticket?.robot_code || "",
        robot_type: a.robot_type || ticketDetail?.ticket?.process_type || "unknown",
        target_file_path: ticketDetail?.local_robot?.path || "",
        sql_commands: editableSql
          .split(";")
          .map((s) => s.trim())
          .filter(Boolean)
          .map((s) => `${s};`),
        sqlite_columns_to_review: editableColsReview
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
        sqlite_drop_columns: editableDropCols
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
        sqlite_targets: editableSqliteTargets
          .split("\n")
          .map((s) => s.trim())
          .filter(Boolean),
        anomaly_cleanup_paths: editableAnomalyPaths
          .split("\n")
          .map((s) => s.trim())
          .filter(Boolean),
        dag_id: editableDagId.trim(),
        dag_conf: parsedConf,
        code_patch: editableCode,
        taiga_status_id: targetTaigaStatusId ? Number(targetTaigaStatusId) : null,
        taiga_comment: editableComment,
      };
      const res = await api.post("/monitor/execute", payload);
      setToast({
        type: "success",
        title: "Acción ejecutada",
        message: res.data?.message || res.data?.saved_path || res.data?.output || "Operación completada.",
      });
      setConfirmModal((prev) => ({ ...prev, isOpen: false }));
      if (action === "update_taiga") {
        loadTickets();
        selectTicket(selectedRef);
      }
    } catch (err) {
      setToast({
        type: "error",
        title: "Error ejecutando acción",
        message: err.response?.data?.detail || err.message,
      });
      setConfirmModal((prev) => ({ ...prev, isOpen: false }));
    } finally {
      setExecuting(false);
    }
  };

  const filteredTickets = tickets.filter((t) => {
    if (!searchQuery.trim()) return true;
    const q = searchQuery.toLowerCase();
    return (
      String(t.ref).includes(q) ||
      (t.subject || "").toLowerCase().includes(q) ||
      (t.robot_code || "").toLowerCase().includes(q)
    );
  });

  const monitorLogs = externalLogs.filter((l) => !l.source || l.source === "monitor");
  const remoteEv = ticketDetail?.remote_evidence;

  return (
    <div className="space-y-6">
      {toast && <Toast {...toast} onClose={() => setToast(null)} />}

      <ConfirmModal
        isOpen={confirmModal.isOpen}
        title={confirmModal.title}
        message={confirmModal.message}
        variant={confirmModal.variant}
        loading={executing}
        onConfirm={confirmExecute}
        onCancel={() => setConfirmModal((prev) => ({ ...prev, isOpen: false }))}
      />

      {/* Header */}
      <div className="bg-white border border-[#e8e8e8] rounded-[4px] p-5 flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2.5">
            <Activity className="w-5 h-5 text-[#024ad8]" />
            <h1 className="text-lg font-bold text-[#1a1a1a]">
              Monitoreo & Auto-Reparación Asistida por IA
            </h1>
            <Badge variant="info">Human-in-the-Loop</Badge>
          </div>
          <p className="text-xs text-[#636363] mt-1">
            Sincroniza incidentes desde Taiga Kanban, inspecciona SQLites remotos vía SSH + platform_db, analiza con Gemini y ejecuta reparaciones tras validación del revisor.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <input
            type="text"
            value={projectSlug}
            onChange={(e) => setProjectSlug(e.target.value)}
            placeholder="Slug proyecto Taiga"
            className="text-xs border border-[#d4d4d4] rounded-[4px] px-2.5 py-1.5 w-56 focus:outline-none focus:border-[#024ad8]"
          />
          <select
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value);
              loadTickets(projectSlug, e.target.value);
            }}
            className="text-xs border border-[#d4d4d4] rounded-[4px] px-2.5 py-1.5 bg-white focus:outline-none focus:border-[#024ad8]"
          >
            <option value="Todos">Todos los estados</option>
            {!statuses.some((st) => (st.name || "").toLowerCase() === "new") && (
              <option value="New">New</option>
            )}
            {statuses.map((st) => (
              <option key={st.id} value={st.name}>
                {st.name}
              </option>
            ))}
          </select>
          <button
            onClick={() => loadTickets()}
            disabled={loadingTickets}
            className="flex items-center gap-1.5 text-xs font-semibold px-3 py-1.5 bg-[#024ad8] text-white rounded-[4px] hover:bg-[#023bb0] disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loadingTickets ? "animate-spin" : ""}`} />
            Sincronizar Taiga
          </button>
          <a
            href={`https://investigaciontaiga.datax.com.bo/project/${projectSlug}/kanban`}
            target="_blank"
            rel="noreferrer"
            className="flex items-center gap-1 text-xs font-medium px-2.5 py-1.5 border border-[#d4d4d4] text-[#1a1a1a] rounded-[4px] hover:bg-[#f7f7f7]"
          >
            <ExternalLink className="w-3.5 h-3.5" />
            Abrir Taiga
          </a>
        </div>
      </div>

      {/* Main Grid */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Left: Ticket List */}
        <div className="lg:col-span-4 bg-white border border-[#e8e8e8] rounded-[4px] flex flex-col max-h-[820px]">
          <div className="p-3 border-b border-[#e8e8e8] flex items-center gap-2">
            <Search className="w-4 h-4 text-[#636363]" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Buscar por #ref, robot o título..."
              className="text-xs w-full focus:outline-none"
            />
            <span className="text-[11px] text-[#636363] font-mono">
              {filteredTickets.length}
            </span>
          </div>

          <div className="flex-1 overflow-y-auto divide-y divide-[#f0f0f0]">
            {loadingTickets && tickets.length === 0 ? (
              <div className="p-6 text-center text-xs text-[#636363]">
                Cargando incidentes desde Taiga...
              </div>
            ) : filteredTickets.length === 0 ? (
              <div className="p-6 text-center text-xs text-[#636363]">
                No se encontraron tarjetas para este filtro.
              </div>
            ) : (
              filteredTickets.map((t) => {
                const isSelected = selectedRef === t.ref;
                return (
                  <button
                    key={t.id}
                    onClick={() => selectTicket(t.ref)}
                    className={`w-full text-left p-3.5 transition-colors hover:bg-[#f7f9ff] ${
                      isSelected ? "bg-[#eef4ff] border-l-4 border-l-[#024ad8]" : ""
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2 mb-1">
                      <span className="text-xs font-mono font-bold text-[#024ad8]">
                        #{t.ref}
                      </span>
                      <span
                        className="text-[10px] font-semibold px-2 py-0.5 rounded-full border"
                        style={{
                          borderColor: t.status_color || "#d4d4d4",
                          color: "#1a1a1a",
                          backgroundColor: "#f7f7f7",
                        }}
                      >
                        {t.status}
                      </span>
                    </div>
                    <div className="text-xs font-semibold text-[#1a1a1a] line-clamp-2">
                      {t.subject}
                    </div>
                    <div className="flex items-center gap-2 mt-2 text-[11px] text-[#636363]">
                      {t.robot_code && (
                        <span className="font-mono bg-[#f7f7f7] px-1.5 py-0.5 rounded border border-[#e8e8e8]">
                          {t.robot_code}
                        </span>
                      )}
                      <span className="truncate">{t.assigned_to}</span>
                    </div>
                  </button>
                );
              })
            )}
          </div>
        </div>

        {/* Right: Evidence + AI Analysis + Human Approval */}
        <div className="lg:col-span-8 space-y-4">
          {!selectedRef ? (
            <div className="bg-white border border-[#e8e8e8] rounded-[4px] p-12 text-center text-sm text-[#636363]">
              Selecciona un incidente de la izquierda para inspeccionar su evidencia (Taiga + DB + SQLites SSH) y analizarlo con Gemini.
            </div>
          ) : loadingDetail ? (
            <div className="bg-white border border-[#e8e8e8] rounded-[4px] p-12 text-center text-sm text-[#636363]">
              Recolectando evidencia de Taiga, platform_db, servidor SSH y repositorio local...
            </div>
          ) : ticketDetail ? (
            <>
              {/* Ticket & Evidence Card */}
              <div className="bg-white border border-[#e8e8e8] rounded-[4px] p-5 space-y-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="text-xs font-mono font-bold text-[#024ad8]">
                        #{ticketDetail.ticket.ref}
                      </span>
                      <Badge variant="default">{ticketDetail.ticket.status}</Badge>
                      {ticketDetail.ticket.robot_code && (
                        <Badge variant="info">{ticketDetail.ticket.robot_code}</Badge>
                      )}
                    </div>
                    <h2 className="text-base font-bold text-[#1a1a1a] mt-1">
                      {ticketDetail.ticket.subject}
                    </h2>
                  </div>

                  <div className="flex items-center gap-2">
                    <button
                      onClick={handleAnalyze}
                      disabled={analyzing || autoResolving}
                      className="flex items-center gap-2 text-xs font-semibold px-4 py-2 bg-[#1a1a1a] text-white rounded-[4px] hover:bg-[#333333] disabled:opacity-50"
                    >
                      <Sparkles className={`w-4 h-4 text-[#60a5fa] ${analyzing ? "animate-pulse" : ""}`} />
                      {analyzing ? "Analizando..." : "Analizar con Agente IA"}
                    </button>
                    <button
                      onClick={handleAutoResolve}
                      disabled={analyzing || autoResolving}
                      className="flex items-center gap-2 text-xs font-semibold px-4 py-2 bg-emerald-600 text-white rounded-[4px] hover:bg-emerald-700 disabled:opacity-50"
                    >
                      <Play className={`w-4 h-4 ${autoResolving ? "animate-pulse" : ""}`} />
                      {autoResolving ? "Resolviendo..." : "Auto-Resolver Todo (IA)"}
                    </button>
                  </div>
                </div>

                {/* Quick Context Pills (DB, Local, SSH Remote) */}
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
                  <div className="p-2.5 bg-[#f7f7f7] border border-[#e8e8e8] rounded-[4px]">
                    <div className="font-semibold text-[#1a1a1a] flex items-center gap-1.5 mb-1">
                      <Database className="w-3.5 h-3.5 text-[#024ad8]" />
                      platform_db.report
                    </div>
                    {ticketDetail.db_context?.report ? (
                      <div className="font-mono text-[11px] text-[#3d3d3d] space-y-0.5">
                        <div>
                          id: <b>{ticketDetail.db_context.report.id_report}</b> | ext:{" "}
                          <b>{ticketDetail.db_context.report.file_extension || "NULL"}</b>
                        </div>
                        <div>
                          conv: {ticketDetail.db_context.report.converted_to} | mig:{" "}
                          {ticketDetail.db_context.report.migrated_to}
                        </div>
                      </div>
                    ) : (
                      <div className="text-[11px] text-[#636363]">
                        {ticketDetail.db_context?.connected
                          ? "Sin fila coincidente."
                          : "Sin conexión a platform_db."}
                      </div>
                    )}
                  </div>

                  <div className="p-2.5 bg-[#f7f7f7] border border-[#e8e8e8] rounded-[4px] overflow-hidden min-w-0">
                    <div className="font-semibold text-[#1a1a1a] flex items-center gap-1.5 mb-1">
                      <Server className="w-3.5 h-3.5 text-[#024ad8]" />
                      Servidor SSH / SQLites
                    </div>
                    {remoteEv?.available ? (
                      <div className="font-mono text-[11px] text-[#3d3d3d] space-y-0.5">
                        <div className="break-all line-clamp-2">
                          cols_review:{" "}
                          <b>
                            {JSON.stringify(remoteEv.reference_sqlite?.columns_to_review || [])}
                          </b>
                        </div>
                        <div>
                          anomalías: <b>{(remoteEv.anomaly_dirs || []).length}</b> | targets:{" "}
                          <b>{(remoteEv.sqlite_targets || []).length}</b>
                        </div>
                      </div>
                    ) : (
                      <div className="text-[11px] text-[#636363] truncate">
                        SSH no disponible ({remoteEv?.error || "sin VPN"})
                      </div>
                    )}
                  </div>

                  <div className="p-2.5 bg-[#f7f7f7] border border-[#e8e8e8] rounded-[4px]">
                    <div className="font-semibold text-[#1a1a1a] flex items-center gap-1.5 mb-1">
                      <Code2 className="w-3.5 h-3.5 text-[#024ad8]" />
                      Código Local
                    </div>
                    <div className="font-mono text-[11px] text-[#3d3d3d] truncate">
                      {ticketDetail.local_robot?.found
                        ? ticketDetail.local_robot.path
                        : "Archivo .py no encontrado localmente"}
                    </div>
                  </div>
                </div>

                {/* Comparison summary if SSH detected Reference vs Anomaly SQLite */}
                {remoteEv?.available && remoteEv.reference_sqlite?.nv_stats && (
                  <div className="p-3 bg-[#f7f9ff] border border-[#c9e0fc] rounded-[4px] text-[11px] font-mono space-y-1">
                    <div className="font-sans font-semibold text-xs text-[#0e3191]">
                      Comparación de Niveles (SQLite Referencia vs Anomalía)
                    </div>
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                      <div>
                        <span className="font-bold">Referencia ({remoteEv.reference_sqlite.max_fecha}):</span>{" "}
                        {Object.entries(remoteEv.reference_sqlite.nv_stats).map(([k, v]) => (
                          <div key={k} className="truncate">
                            {k}: {v.distinct_count} distintos ({(v.samples || []).slice(0, 3).join(", ")})
                          </div>
                        ))}
                      </div>
                      {remoteEv.anomaly_sqlite?.nv_stats && (
                        <div>
                          <span className="font-bold">Anomalía ({remoteEv.anomaly_sqlite.max_fecha}):</span>{" "}
                          {Object.entries(remoteEv.anomaly_sqlite.nv_stats).map(([k, v]) => (
                            <div key={k} className="truncate">
                              {k}: {v.distinct_count} distintos ({(v.samples || []).slice(0, 3).join(", ")})
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                )}

                {/* Description / Logs from Taiga */}
                <div>
                  <div className="text-xs font-semibold text-[#1a1a1a] mb-1">
                    Descripción / Logs en Taiga
                  </div>
                  <pre className="text-[11px] font-mono bg-[#1a1a1a] text-[#e8e8e8] p-3 rounded-[4px] max-h-44 overflow-auto whitespace-pre-wrap">
                    {ticketDetail.ticket.description || "(Sin descripción)"}
                  </pre>
                </div>

                {/* Optional Extra Logs */}
                <div>
                  <label className="block text-xs font-semibold text-[#1a1a1a] mb-1">
                    Logs adicionales de Airflow / Traceback (opcional)
                  </label>
                  <textarea
                    rows={2}
                    value={extraLogs}
                    onChange={(e) => setExtraLogs(e.target.value)}
                    placeholder="Pega aquí líneas adicionales del log de Airflow si el ticket de Taiga no las incluye..."
                    className="w-full text-xs font-mono border border-[#d4d4d4] rounded-[4px] p-2 focus:outline-none focus:border-[#024ad8]"
                  />
                </div>
              </div>

              {/* AI Analysis & Human-in-the-Loop Validation */}
              {aiResult?.analysis && (
                <div className="bg-white border-2 border-[#024ad8] rounded-[4px] p-5 space-y-4">
                  {(() => {
                    const a = aiResult.analysis;
                    const sev = SEVERITY_BADGE[a.severity] || SEVERITY_BADGE.manual_review;
                    return (
                      <>
                        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#e8e8e8] pb-3">
                          <div className="flex items-center gap-2">
                            <ShieldCheck className="w-5 h-5 text-[#024ad8]" />
                            <h3 className="text-sm font-bold text-[#1a1a1a]">
                              Diagnóstico IA: [{a.category}] {a.category_label}
                            </h3>
                          </div>
                          <div className="flex items-center gap-2">
                            <span className={`text-[11px] font-semibold px-2.5 py-0.5 rounded border ${sev.cls}`}>
                              {sev.label}
                            </span>
                            <span className="text-[11px] font-mono text-[#636363]">
                              Modelo: {aiResult.model_used}
                            </span>
                          </div>
                        </div>

                        <div>
                          <div className="text-xs font-semibold text-[#1a1a1a] mb-1">Causa Raíz</div>
                          <p className="text-xs text-[#3d3d3d] bg-[#f7f7f7] p-3 rounded-[4px] border border-[#e8e8e8]">
                            {a.root_cause}
                          </p>
                        </div>

                        {Array.isArray(a.resolution_plan) && a.resolution_plan.length > 0 && (
                          <div className="p-3 bg-emerald-50 border border-emerald-200 rounded-[4px]">
                            <div className="text-xs font-bold text-emerald-900 mb-1">
                              Solución que aplicará la IA (para tu validación)
                            </div>
                            <ol className="list-decimal list-inside text-xs text-emerald-900 space-y-0.5">
                              {a.resolution_plan.map((step, i) => (
                                <li key={i}>{step}</li>
                              ))}
                            </ol>
                          </div>
                        )}

                        {Array.isArray(aiResult.agent_trace) && aiResult.agent_trace.length > 0 && (
                          <details className="bg-[#f7f7f7] border border-[#e8e8e8] rounded-[4px] p-2.5 text-xs">
                            <summary className="cursor-pointer font-semibold text-[#1a1a1a]">
                              Investigación autónoma del agente ({aiResult.agent_trace.length} consulta(s))
                            </summary>
                            <div className="mt-2 space-y-1.5 font-mono text-[11px]">
                              {aiResult.agent_trace.map((tr, idx) => (
                                <div key={idx} className="p-2 bg-white border border-[#e8e8e8] rounded-[4px]">
                                  <div className="font-bold text-[#024ad8]">
                                    {idx + 1}. {tr.tool}({JSON.stringify(tr.args)})
                                  </div>
                                  <div className="text-[#636363] break-all mt-0.5">{tr.summary}</div>
                                </div>
                              ))}
                            </div>
                          </details>
                        )}

                        {a.needs_more_evidence && (
                          <div className="p-3 bg-amber-50 border border-amber-200 rounded-[4px] text-xs text-amber-900 flex items-start gap-2">
                            <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
                            <div>
                              <b>Evidencia adicional sugerida:</b> {a.needs_more_evidence}
                            </div>
                          </div>
                        )}

                        {/* 1. SQLite columns_to_review + Anomaly Cleanup (B.3 / B.4 / B.5) */}
                        {(editableColsReview || editableDropCols || editableSqliteTargets || editableAnomalyPaths) && (
                          <div className="p-3.5 bg-[#f7f7f7] border border-[#d4d4d4] rounded-[4px] space-y-2.5">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="text-xs font-bold text-[#1a1a1a] flex items-center gap-1.5">
                                <Trash2 className="w-3.5 h-3.5 text-[#024ad8]" />
                                Reparación de SQLite (`columns_to_review`) & Limpieza de Anomalías
                              </div>
                              <button
                                onClick={() => requestExecute("fix_sqlite_and_clean")}
                                className="flex items-center gap-1.5 text-xs font-semibold px-3 py-1 bg-amber-600 text-white rounded-[4px] hover:bg-amber-700"
                              >
                                <Play className="w-3.5 h-3.5" />
                                Aprobar y Reparar SQLite + Limpiar
                              </button>
                            </div>
                            <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                              <div>
                                <label className="block text-[11px] font-semibold text-[#3d3d3d] mb-0.5">
                                  Nuevas columnas en columns_to_review (separadas por coma)
                                </label>
                                <input
                                  type="text"
                                  value={editableColsReview}
                                  onChange={(e) => setEditableColsReview(e.target.value)}
                                  placeholder="ej. nv4"
                                  className="w-full text-xs font-mono border border-[#d4d4d4] rounded-[4px] px-2 py-1 bg-white"
                                />
                              </div>
                              <div>
                                <label className="block text-[11px] font-semibold text-[#3d3d3d] mb-0.5">
                                  Columnas obsoletas a eliminar (B.5, separadas por coma)
                                </label>
                                <input
                                  type="text"
                                  value={editableDropCols}
                                  onChange={(e) => setEditableDropCols(e.target.value)}
                                  placeholder="ej. nv5"
                                  className="w-full text-xs font-mono border border-[#d4d4d4] rounded-[4px] px-2 py-1 bg-white"
                                />
                              </div>
                              <div className="md:col-span-2">
                                <label className="block text-[11px] font-semibold text-[#3d3d3d] mb-0.5">
                                  Carpetas __* a eliminar (1 por línea)
                                </label>
                                <textarea
                                  rows={2}
                                  value={editableAnomalyPaths}
                                  onChange={(e) => setEditableAnomalyPaths(e.target.value)}
                                  className="w-full text-[11px] font-mono border border-[#d4d4d4] rounded-[4px] p-1.5 bg-white"
                                />
                              </div>
                            </div>
                            <div>
                              <label className="block text-[11px] font-semibold text-[#3d3d3d] mb-0.5">
                                SQLites remotos a actualizar (1 por línea)
                              </label>
                              <textarea
                                rows={2}
                                value={editableSqliteTargets}
                                onChange={(e) => setEditableSqliteTargets(e.target.value)}
                                className="w-full text-[11px] font-mono border border-[#d4d4d4] rounded-[4px] p-1.5 bg-white"
                              />
                            </div>
                          </div>
                        )}

                        {/* 2. Reviewer-Editable SQL Section */}
                        {(editableSql || a.severity === "metadata_fix") && (
                          <div className="space-y-2">
                            <div className="flex items-center justify-between">
                              <label className="text-xs font-semibold text-[#1a1a1a] flex items-center gap-1.5">
                                <Database className="w-3.5 h-3.5 text-[#024ad8]" />
                                SQL Propuesto en platform_db (revisar/editar antes de aprobar)
                              </label>
                              <button
                                onClick={() => requestExecute("run_sql")}
                                disabled={!editableSql.trim()}
                                className="flex items-center gap-1.5 text-xs font-semibold px-3 py-1 bg-amber-600 text-white rounded-[4px] hover:bg-amber-700 disabled:opacity-50"
                              >
                                <Play className="w-3.5 h-3.5" />
                                Aprobar y Ejecutar SQL
                              </button>
                            </div>
                            <textarea
                              rows={3}
                              value={editableSql}
                              onChange={(e) => setEditableSql(e.target.value)}
                              className="w-full text-xs font-mono bg-[#1a1a1a] text-[#a7f3d0] p-2.5 rounded-[4px] border border-[#3d3d3d]"
                            />
                          </div>
                        )}

                        {/* 3. Reviewer-Editable Code Patch Section */}
                        {(editableCode || a.severity === "code_fix") && (
                          <div className="space-y-2">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex items-center gap-2">
                                <label className="text-xs font-semibold text-[#1a1a1a] flex items-center gap-1.5">
                                  <Code2 className="w-3.5 h-3.5 text-[#024ad8]" />
                                  Parche de Código Propuesto
                                </label>
                                {aiResult.guardrail_check && (
                                  <span
                                    className={`text-[10px] font-semibold px-2 py-0.5 rounded ${
                                      aiResult.guardrail_check.passed
                                        ? "bg-emerald-50 text-emerald-700 border border-emerald-200"
                                        : "bg-rose-50 text-rose-700 border border-rose-200"
                                    }`}
                                  >
                                    {aiResult.guardrail_check.passed
                                      ? "Regla 2 Métodos OK"
                                      : aiResult.guardrail_check.message}
                                  </span>
                                )}
                              </div>
                              <button
                                onClick={() => requestExecute("save_code")}
                                disabled={!editableCode.trim()}
                                className="flex items-center gap-1.5 text-xs font-semibold px-3 py-1 bg-[#024ad8] text-white rounded-[4px] hover:bg-[#023bb0] disabled:opacity-50"
                              >
                                <Save className="w-3.5 h-3.5" />
                                Aprobar y Guardar Código
                              </button>
                            </div>
                            {a.code_patch_summary && (
                              <p className="text-[11px] text-[#636363]">{a.code_patch_summary}</p>
                            )}
                            <textarea
                              rows={10}
                              value={editableCode}
                              onChange={(e) => setEditableCode(e.target.value)}
                              className="w-full text-xs font-mono bg-[#1a1a1a] text-[#e8e8e8] p-3 rounded-[4px] border border-[#3d3d3d]"
                            />
                          </div>
                        )}

                        {/* 4. Airflow DAG Trigger & 4-Surface Verification */}
                        <div className="p-3.5 bg-[#f7f7f7] border border-[#d4d4d4] rounded-[4px] space-y-2.5">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="text-xs font-bold text-[#1a1a1a] flex items-center gap-1.5">
                              <Rocket className="w-3.5 h-3.5 text-[#024ad8]" />
                              Re-disparo en Airflow & Verificación de 4 Superficies
                            </div>
                            <div className="flex items-center gap-2">
                              <button
                                onClick={() => requestExecute("trigger_dag")}
                                disabled={!editableDagId.trim()}
                                className="flex items-center gap-1.5 text-xs font-semibold px-3 py-1 bg-[#024ad8] text-white rounded-[4px] hover:bg-[#023bb0] disabled:opacity-50"
                              >
                                <Rocket className="w-3.5 h-3.5" />
                                Disparar DAG
                              </button>
                              <button
                                onClick={handleVerifySurfaces}
                                disabled={verifying}
                                className="flex items-center gap-1.5 text-xs font-semibold px-3 py-1 bg-[#1a1a1a] text-white rounded-[4px] hover:bg-[#333333] disabled:opacity-50"
                              >
                                <ShieldCheck className="w-3.5 h-3.5" />
                                {verifying ? "Verificando..." : "Verificar 4 Superficies"}
                              </button>
                            </div>
                          </div>
                          <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                            <div>
                              <label className="block text-[11px] font-semibold text-[#3d3d3d] mb-0.5">
                                DAG ID
                              </label>
                              <input
                                type="text"
                                value={editableDagId}
                                onChange={(e) => setEditableDagId(e.target.value)}
                                className="w-full text-xs font-mono border border-[#d4d4d4] rounded-[4px] px-2 py-1 bg-white"
                              />
                            </div>
                            <div>
                              <label className="block text-[11px] font-semibold text-[#3d3d3d] mb-0.5">
                                Parámetros (--conf JSON)
                              </label>
                              <input
                                type="text"
                                value={editableDagConf}
                                onChange={(e) => setEditableDagConf(e.target.value)}
                                className="w-full text-xs font-mono border border-[#d4d4d4] rounded-[4px] px-2 py-1 bg-white"
                              />
                            </div>
                          </div>

                          {verifyReport && (
                            <pre className="text-[11px] font-mono bg-[#1a1a1a] text-[#e8e8e8] p-2.5 rounded-[4px] max-h-40 overflow-auto">
                              {JSON.stringify(verifyReport, null, 2)}
                            </pre>
                          )}
                        </div>

                        {/* 5. Taiga Coordination Section */}
                        <div className="pt-3 border-t border-[#e8e8e8] space-y-2">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <label className="text-xs font-semibold text-[#1a1a1a] flex items-center gap-1.5">
                              <MessageSquare className="w-3.5 h-3.5 text-[#024ad8]" />
                              Actualizar / Cerrar en Taiga
                            </label>
                            <div className="flex items-center gap-2">
                              <select
                                value={targetTaigaStatusId}
                                onChange={(e) => setTargetTaigaStatusId(e.target.value)}
                                className="text-xs border border-[#d4d4d4] rounded-[4px] px-2 py-1 bg-white"
                              >
                                <option value="">No cambiar estado</option>
                                {statuses.map((st) => (
                                  <option key={st.id} value={st.id}>
                                    Mover a: {st.name}
                                  </option>
                                ))}
                              </select>
                              <button
                                onClick={() => requestExecute("update_taiga")}
                                className="flex items-center gap-1.5 text-xs font-semibold px-3 py-1 bg-emerald-600 text-white rounded-[4px] hover:bg-emerald-700"
                              >
                                <CheckCircle2 className="w-3.5 h-3.5" />
                                Publicar en Taiga
                              </button>
                            </div>
                          </div>
                          <textarea
                            rows={2}
                            value={editableComment}
                            onChange={(e) => setEditableComment(e.target.value)}
                            placeholder="Comentario técnico para Taiga..."
                            className="w-full text-xs border border-[#d4d4d4] rounded-[4px] p-2 focus:outline-none focus:border-[#024ad8]"
                          />
                        </div>
                      </>
                    );
                  })()}
                </div>
              )}
            </>
          ) : null}

          {/* Terminal Logs */}
          <div className="bg-white border border-[#e8e8e8] rounded-[4px] p-4">
            <div className="flex items-center gap-2 text-xs font-semibold text-[#1a1a1a] mb-2">
              <Terminal className="w-4 h-4 text-[#024ad8]" />
              Logs de Monitoreo
            </div>
            <TerminalLogs logs={monitorLogs} onClear={onClearLogs} />
          </div>
        </div>
      </div>
    </div>
  );
}
