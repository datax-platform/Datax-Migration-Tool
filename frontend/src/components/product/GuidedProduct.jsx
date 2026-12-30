import React, { useState } from "react";
import { AlertTriangle, Check, Copy, Database, FileCode2, FileDown, Search, Settings2 } from "lucide-react";

const fmt = (n) => (n == null ? "—" : Number(n).toLocaleString("es"));
const show = (v) => (v == null || v === "" || v === "." ? "(vacío)" : String(v));
const field = "h-9 px-3 text-sm border border-[#dcdcdc] rounded-[4px] bg-white text-[#1a1a1a] disabled:bg-[#f7f7f7]";

function Step({ n, title, status, summary, action, children }) {
  const locked = status === "locked";
  return (
    <section aria-label={`Paso ${n}: ${title}`}
      className={`border rounded-[6px] ${status === "active" ? "border-[#024ad8] bg-white" : "border-[#e8e8e8] bg-white"}`}>
      <div className="flex items-center gap-3 px-5 py-4">
        <span className={`w-7 h-7 shrink-0 rounded-full flex items-center justify-center text-sm font-bold ${
          status === "done" ? "bg-emerald-600 text-white" : status === "active" ? "bg-[#024ad8] text-white" : "bg-[#f0f0f0] text-[#636363]"}`}>
          {status === "done" ? <Check className="w-4 h-4" /> : n}
        </span>
        <div className="min-w-0 flex-1">
          <h2 className={`text-base font-bold ${locked ? "text-[#636363]" : "text-[#1a1a1a]"}`}>{title}</h2>
          {summary && <p className="text-sm text-[#636363] break-words">{summary}</p>}
        </div>
        {action}
      </div>
      {!locked && React.Children.toArray(children).length > 0 && <div className="px-5 pb-5 sm:pl-[60px] space-y-4">{children}</div>}
    </section>
  );
}

function Choice({ name, checked, onChange, title, text, disabled }) {
  return (
    <label className={`flex items-start gap-2.5 p-3 border rounded-[6px] cursor-pointer ${checked ? "border-[#024ad8] bg-[#f4f8ff]" : "border-[#dcdcdc] bg-white"}`}>
      <input type="radio" name={name} checked={checked} onChange={onChange} disabled={disabled} className="mt-1" />
      <span><span className="block text-sm font-semibold text-[#1a1a1a]">{title}</span>
        <span className="block text-xs text-[#636363]">{text}</span></span>
    </label>
  );
}

function Fact({ label, value, ok }) {
  return (
    <div className="px-4 py-3">
      <dt className="text-xs text-[#636363]">{label}</dt>
      <dd className={`text-lg font-bold tabular-nums ${ok === false ? "text-[#8a5a00]" : "text-[#1a1a1a]"}`}>{value}</dd>
    </div>
  );
}

function SampleTable({ sample }) {
  if (!sample?.columns?.length) return null;
  return (
    <div className="overflow-x-auto border border-[#e8e8e8] rounded-[4px]">
      <table className="text-xs w-full">
        <thead className="bg-[#f7f7f7]"><tr>
          {sample.columns.map((c) => <th key={c} className="text-left px-2.5 py-2 font-semibold whitespace-nowrap">{c}</th>)}
        </tr></thead>
        <tbody>
          {sample.rows.slice(0, 8).map((r, i) => (
            <tr key={i} className="border-t border-[#f0f0f0]">
              {sample.columns.map((c, j) => <td key={c} className="px-2.5 py-1.5 whitespace-nowrap">{String((Array.isArray(r) ? r[j] : r[c]) ?? "")}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Los 4 pasos para crear un producto. El estado y las llamadas viven en ProductView. */
export function GuidedProduct(p) {
  const [search, setSearch] = useState("");
  const [viewing, setViewing] = useState("");

  const withExample = p.useExample;
  const chosen = p.selectedReports.length > 0 && (withExample ? Boolean(p.refDb && p.refDbTable) : p.selectedReports.length === 1);
  const names = !withExample ? p.namePairs : [];
  const plus = p.csvResult?.preview?.plus;
  const built = withExample ? Boolean(p.autoBuild) : Boolean(plus?.ok);
  const busy = p.autoBuilding || p.suggestingNames || p.csvLoading;
  const started = built || names.length > 0;

  const q = search.trim().toLowerCase();
  const reports = p.availableReports
    .filter((r) => !q || r.code.toLowerCase().includes(q) || (r.name || "").toLowerCase().includes(q)).slice(0, 30);
  const nameOf = (code) => p.availableReports.find((r) => r.code === code)?.name || "";
  const typeLabel = p.productType === "dbt" ? "DBT" : "Python";

  const cs = p.autoBuild?.comparison?.column_structure || {};
  const d = p.autoBuild?.differences || {};
  const byEntity = {};
  (d.items || []).forEach((x) => { (byEntity[x.entity] = byEntity[x.entity] || []).push(x); });
  const issues = (p.csvResult?.validation?.issues || []).filter((i) => i.level === "error" || i.level === "warning");

  return (
    <div className="space-y-4 max-w-5xl">
      {/* 1 */}
      <Step n={1} title="Elegir" status={started ? "done" : "active"}
        summary={started ? `${p.selectedReports.join(", ")} · ${withExample ? `como ${p.refDbTable}` : "sin tabla de ejemplo"} · robot ${typeLabel}` : "Qué datos usar y cómo debe quedar el producto."}
        action={started && <button type="button" disabled={busy} onClick={p.onChangeChoice} className="hp-btn hp-btn-outline-ink text-xs h-9 px-3">Cambiar</button>}>
        {!started && (
          <>
            <div className="space-y-2">
              <label htmlFor="gp-search" className="block text-sm font-semibold">Reporte migrado</label>
              {p.selectedReports.map((c) => (
                <div key={c} className="flex items-center justify-between gap-3 px-3 py-2 rounded-[4px] border border-[#024ad8] bg-[#f4f8ff] text-sm">
                  <span className="min-w-0"><b className="font-mono">{c}</b> <span className="text-[#636363]">{nameOf(c)}</span></span>
                  <button type="button" disabled={busy} onClick={() => p.onRemoveReport(c)} className="text-xs font-semibold text-[#024ad8]">Quitar</button>
                </div>
              ))}
              <div className="relative">
                <Search className="w-4 h-4 text-[#636363] absolute left-2.5 top-2.5" />
                <input id="gp-search" type="text" value={search} disabled={busy} onChange={(e) => setSearch(e.target.value)}
                  placeholder={p.selectedReports.length ? "Agregar otro reporte" : "Buscar por código o nombre"} className={`${field} w-full pl-9`} />
              </div>
              {(q || !p.selectedReports.length) && (
                <div className="max-h-56 overflow-y-auto border border-[#e8e8e8] rounded-[4px] divide-y divide-[#f0f0f0]">
                  {p.loadingOverview && !reports.length && <p className="p-3 text-sm text-[#636363]">Cargando reportes...</p>}
                  {!p.loadingOverview && !reports.length && <p className="p-3 text-sm text-[#636363]">No hay reportes con ese texto.</p>}
                  {reports.filter((r) => !p.selectedReports.includes(r.code)).map((r) => (
                    <button key={r.code} type="button" disabled={busy} onClick={() => { p.onAddReport(r.code); setSearch(""); }}
                      className="w-full text-left px-3 py-2 text-sm hover:bg-[#f4f8ff]">
                      <span className="font-mono font-semibold">{r.code}</span> <span className="text-[#636363]">{r.name}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>

            <fieldset className="space-y-2">
              <legend className="text-sm font-semibold mb-2">¿Tienes una tabla de ejemplo del producto final?</legend>
              <div className="grid sm:grid-cols-2 gap-2">
                <Choice name="gp-example" checked={withExample} disabled={busy} onChange={() => p.setUseExample(true)} title="Sí" text="El producto tendrá las mismas columnas que el ejemplo." />
                <Choice name="gp-example" checked={!withExample} disabled={busy} onChange={() => p.setUseExample(false)} title="No" text="La herramienta propone los nombres y tú los confirmas." />
              </div>
              {withExample && p.refDb && (
                <label className="block text-xs text-[#636363]">Tabla de ejemplo
                  <select value={p.refDbTable} disabled={busy} onChange={(e) => p.onChangeExample(e.target.value)} className={`${field} block w-full mt-1`}>
                    <option value="">Elige la tabla</option>
                    {p.refDb.tables.map((t) => <option key={t.name} value={t.name}>{t.name}</option>)}
                  </select>
                </label>
              )}
              {withExample && !p.refDb && (
                <div className="p-3 border border-[#e8e8e8] rounded-[6px] space-y-2">
                  <p className="text-sm">Conecta la base donde está la tabla de ejemplo.</p>
                  <div className="grid sm:grid-cols-3 gap-2">
                    {[["host", "Servidor"], ["port", "Puerto"], ["database", "Base de datos"], ["schema_name", "Esquema"], ["user", "Usuario"], ["password", "Contraseña"]].map(([k, l]) => (
                      <label key={k} className="block text-xs text-[#636363]">{l}
                        <input type={k === "password" ? "password" : "text"} autoComplete="off" value={p.refPg[k]}
                          onChange={(e) => p.setRefPg((x) => ({ ...x, [k]: e.target.value }))} className={`${field} block w-full mt-1`} />
                      </label>
                    ))}
                  </div>
                  <button type="button" disabled={p.refDbUploading} onClick={p.onConnect} className="hp-btn hp-btn-ink text-xs h-9 px-4">
                    {p.refDbUploading ? "Conectando..." : "Conectar"}
                  </button>
                </div>
              )}
              {!withExample && p.selectedReports.length > 1 && (
                <p className="text-sm text-[#8a5a00]">Sin tabla de ejemplo se arma un reporte a la vez. Quita los demás.</p>
              )}
            </fieldset>

            <fieldset>
              <legend className="text-sm font-semibold mb-2">Tipo de robot</legend>
              <div className="grid sm:grid-cols-2 gap-2">
                <Choice name="gp-type" checked={p.productType !== "dbt"} onChange={() => p.setProductType("python")} title="Python" text="Transforma los datos con un script." />
                <Choice name="gp-type" checked={p.productType === "dbt"} onChange={() => p.setProductType("dbt")} title="DBT" text="Transforma los datos con una consulta SQL." />
              </div>
            </fieldset>
          </>
        )}
      </Step>

      {/* 2 */}
      <Step n={2} title="Armar" status={built ? "done" : chosen ? "active" : "locked"}
        summary={built ? (withExample ? `Tabla auxiliar: ${(p.autoBuild.aux_used || []).join(", ") || "ninguna"}` : `${names.filter((x) => !x.hidden).length} columnas confirmadas`)
          : chosen ? null : "Primero completa el paso 1."}
        action={built && !withExample && <button type="button" onClick={p.onEditNames} className="hp-btn hp-btn-outline-ink text-xs h-9 px-3">Cambiar nombres</button>}>
        {!built && withExample && (
          <>
            <label className="block text-xs text-[#636363] max-w-md">Tabla auxiliar, si faltan columnas
              <select value={p.autoAuxTable} disabled={busy} onChange={(e) => p.setAutoAuxTable(e.target.value)} className={`${field} block w-full mt-1`}>
                <option value="">Buscarla automáticamente</option>
                <option value="__none__">No usar ninguna</option>
                {p.auxTables.map((t) => <option key={t.name} value={t.name}>{t.name}</option>)}
              </select>
            </label>
            <button type="button" disabled={busy} onClick={p.onBuild} className="hp-btn hp-btn-primary text-xs">
              {p.autoBuilding ? "Armando el producto..." : "Armar producto"}
            </button>
            <p className="text-xs text-[#636363]" role="status">{p.autoBuilding ? "Suele tardar menos de un minuto." : "Solo lee los datos. No modifica la migración."}</p>
          </>
        )}
        {!built && !withExample && names.length === 0 && (
          <button type="button" disabled={busy} onClick={p.onSuggest} className="hp-btn hp-btn-primary text-xs">
            {p.suggestingNames ? "Buscando nombres..." : "Proponer nombres"}
          </button>
        )}
        {!built && !withExample && names.length > 0 && (
          <>
            <p className="text-sm">Pon un nombre claro a cada columna y marca las que deben salir en el producto.</p>
            <div className="border border-[#e8e8e8] rounded-[4px] divide-y divide-[#f0f0f0]">
              {names.map((x) => (
                <div key={x.src} className="flex flex-wrap items-center gap-3 px-3 py-2 text-sm">
                  <span className="w-full sm:w-2/5 min-w-0 text-xs text-[#636363]"><b className="font-mono text-[#1a1a1a]">{x.src}</b>
                    {x.samples?.length > 0 && <span className="block truncate" title={x.samples.join(", ")}>Ej.: {x.samples.slice(0, 3).join(", ")}</span>}
                  </span>
                  <input key={x.dst} type="text" defaultValue={x.dst} aria-label={`Nombre para ${x.src}`}
                    onBlur={(e) => { if (!p.onRename(x.src, e.target.value)) e.target.value = x.dst; }} className={`${field} flex-1 min-w-0`} />
                  <label className="flex items-center gap-1.5 text-xs">
                    <input type="checkbox" checked={!x.hidden} disabled={busy} onChange={(e) => p.onToggleColumn(x.dst, e.target.checked)} />Mostrar
                  </label>
                </div>
              ))}
            </div>
            {plus && !plus.ok && <p className="text-sm text-[#a50e0e]">No se pudo armar: {plus.error}</p>}
            <button type="button" disabled={busy} onClick={p.onPreview} className="hp-btn hp-btn-primary text-xs">
              {p.csvLoading ? "Armando el producto..." : "Confirmar y armar"}
            </button>
          </>
        )}
      </Step>

      {/* 3 */}
      <Step n={3} title="Revisar" status={built ? "active" : "locked"} summary={built ? null : "Aquí verás el resultado antes de entregarlo."}>
        {built && p.configChanged && (
          <p className="text-sm text-[#8a5a00] flex gap-2"><AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
            Cambiaste algo en las opciones avanzadas. Este resumen es de antes del cambio, pero la entrega sí usará lo nuevo.</p>
        )}
        {built && withExample && (
          <>
            <dl className="grid grid-cols-2 lg:grid-cols-4 border border-[#e8e8e8] rounded-[6px] divide-x divide-[#e8e8e8]">
              <Fact label="Filas del producto" value={fmt(p.autoBuild.product_rows)} />
              <Fact label="Columnas iguales al ejemplo" value={`${cs.matched} de ${cs.ref_count}`} ok={cs.matched === cs.ref_count} />
              <Fact label="Filas del ejemplo encontradas" value={`${fmt(d.found)} de ${fmt(d.rows)}`} ok={d.found === d.rows} />
              <Fact label="Con el mismo valor" value={`${fmt(d.values_equal)} de ${fmt(d.rows)}`} ok={d.values_equal === d.rows} />
            </dl>
            {(p.autoBuild.pending || []).map((x) => (
              <p key={x} className="text-sm text-[#8a5a00] flex gap-2"><AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />{x}</p>
            ))}
            {Object.keys(byEntity).length > 0 && (
              <details className="text-sm">
                <summary className="cursor-pointer text-[#8a5a00] font-semibold">
                  {Object.keys(byEntity).length} valores de {d.entity_column} tienen datos distintos en la tabla auxiliar
                </summary>
                <div className="max-h-64 overflow-auto mt-2 space-y-2 text-xs">
                  {Object.entries(byEntity).map(([e, xs]) => (
                    <div key={e}><b>{e}</b>
                      {xs.map((x) => <div key={x.column} className="pl-3">{x.column}: {show(x.ours)}. En el ejemplo: {show(x.reference)}</div>)}
                    </div>
                  ))}
                </div>
              </details>
            )}
          </>
        )}
        {built && !withExample && issues.map((i, k) => (
          <p key={k} className="text-sm text-[#8a5a00] flex gap-2"><AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />{i.message}</p>
        ))}
        {built && (
          <div className="space-y-1.5">
            <h3 className="text-sm font-semibold">Muestra del producto</h3>
            <SampleTable sample={withExample ? p.autoBuild.sample : plus} />
          </div>
        )}
      </Step>

      {/* 4 */}
      <Step n={4} title="Entregar" status={built ? "active" : "locked"} summary={built ? "Elige lo que necesites. Son independientes." : "Descargar, guardar en la base o crear el robot."}>
        {built && (
          <div className="border border-[#e8e8e8] rounded-[6px] divide-y divide-[#e8e8e8]">
            <div className="p-4 flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-3"><FileDown className="w-5 h-5 text-[#024ad8]" />
                <div><h3 className="text-sm font-bold">Archivo CSV</h3><p className="text-xs text-[#636363]">Descarga el producto completo.</p></div></div>
              <button type="button" disabled={p.csvDownloading} onClick={p.onDownload} className="hp-btn hp-btn-outline text-xs h-9 px-4">{p.csvDownloading ? "Preparando..." : "Descargar"}</button>
            </div>

            <div className="p-4 space-y-2">
              <div className="flex flex-wrap items-end justify-between gap-3">
                <div className="flex items-center gap-3"><Database className="w-5 h-5 text-[#024ad8]" />
                  <div><h3 className="text-sm font-bold">Tabla en la base de datos</h3><p className="text-xs text-[#636363]">Se guarda en el esquema datasets.</p></div></div>
                <div className="flex flex-wrap items-end gap-2">
                  <label className="text-xs text-[#636363]">Nombre de la tabla
                    <input type="text" value={p.datasetName} placeholder={p.productCode} onChange={(e) => p.setDatasetName(e.target.value)} className={`${field} block mt-1 w-52`} />
                  </label>
                  <button type="button" disabled={p.datasetSaving} onClick={p.onSaveDataset} className="hp-btn hp-btn-outline text-xs h-9 px-4">{p.datasetSaving ? "Guardando..." : "Guardar tabla"}</button>
                </div>
              </div>
              {p.datasetSaved && <p className="text-sm text-emerald-800" role="status">{p.datasetSaved.replaced ? "Tabla reemplazada" : "Tabla creada"}: <b>{p.datasetSaved.schema}.{p.datasetSaved.table}</b>, {fmt(p.datasetSaved.rows)} filas.</p>}
            </div>

            <div className="p-4 space-y-3">
              <div className="flex flex-wrap items-end justify-between gap-3">
                <div className="flex items-center gap-3"><FileCode2 className="w-5 h-5 text-[#024ad8]" />
                  <div><h3 className="text-sm font-bold">Robot {typeLabel}</h3><p className="text-xs text-[#636363]">Crea el código para que el producto se actualice solo.</p></div></div>
                <div className="flex flex-wrap items-end gap-2">
                  <label className="text-xs text-[#636363]">Tipo
                    <select value={p.productType} onChange={(e) => p.setProductType(e.target.value)} className={`${field} block mt-1`}>
                      <option value="python">Python</option><option value="dbt">DBT</option>
                    </select>
                  </label>
                  <label className="text-xs text-[#636363]">Código del producto
                    <input type="text" value={p.productCode} onChange={(e) => p.setProductCode(e.target.value.toUpperCase())} className={`${field} block mt-1 w-44 font-mono`} />
                  </label>
                  <button type="button" disabled={p.generating} onClick={p.onGenerate} className="hp-btn hp-btn-outline text-xs h-9 px-4">{p.generating ? "Creando..." : "Crear código"}</button>
                </div>
              </div>
              {p.robotReady && (
                <div className="space-y-3">
                  <ul className="border border-[#e8e8e8] rounded-[4px] divide-y divide-[#f0f0f0]">
                    {p.robotFiles.map((f) => (
                      <li key={f.path} className="px-3 py-2 text-sm">
                        <div className="flex items-center justify-between gap-3">
                          <span className="font-mono text-xs break-all">{f.path}</span>
                          <span className="flex gap-3 shrink-0 text-xs font-semibold text-[#024ad8]">
                            <button type="button" onClick={() => setViewing(viewing === f.path ? "" : f.path)}>{viewing === f.path ? "Ocultar" : "Ver"}</button>
                            <button type="button" onClick={() => p.onCopy(f.content, f.path)} className="inline-flex items-center gap-1"><Copy className="w-3 h-3" />Copiar</button>
                          </span>
                        </div>
                        {f.manual && <p className="text-xs text-[#8a5a00] mt-1">Este no se guarda solo: copia su contenido en el archivo del repositorio.</p>}
                        {viewing === f.path && <pre className="mt-2 p-3 max-h-80 overflow-auto bg-[#1a1a1a] text-slate-100 text-xs rounded-[4px]">{f.content}</pre>}
                      </li>
                    ))}
                  </ul>
                  <div className="flex flex-wrap items-center gap-3">
                    <label className="text-xs text-[#636363] flex items-center gap-2">Repositorio
                      <select value={p.targetRepo} onChange={(e) => p.setTargetRepo(e.target.value)} className={field}><option value="v1">V1</option><option value="v2">V2</option></select>
                    </label>
                    <label className="text-sm flex items-center gap-2"><input type="checkbox" checked={p.saveDag} onChange={(e) => p.setSaveDag(e.target.checked)} />Incluir el DAG</label>
                    <button type="button" disabled={p.saving} onClick={p.onSaveRobot} className="hp-btn hp-btn-primary text-xs h-9 px-4">{p.saving ? "Guardando..." : "Guardar robot"}</button>
                  </div>
                </div>
              )}
            </div>
          </div>
        )}
      </Step>

      <button type="button" onClick={p.onAdvanced} disabled={busy} className="inline-flex items-center gap-2 text-sm font-semibold text-[#024ad8] disabled:opacity-50">
        <Settings2 className="w-4 h-4" />Opciones avanzadas
      </button>
    </div>
  );
}
