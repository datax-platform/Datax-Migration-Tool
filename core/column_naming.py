"""Sugerencia de nombres de columnas para productos.

Flujo de datos: descarga -> conversión -> migración -> producto. El producto lee la tabla
de MIGRACIÓN (titulo*, nv*, fecha, metrica, unidad_metrica, valor...), así que cada columna
de esa tabla necesita un nombre de negocio (`select`) y un alias de presentación (csv_sql).

Fuentes, de más a menos confiable:
  1. Productos que ya existen en V1/V2 (mismo reporte o reporte hermano): nombres decididos por el equipo.
  2. Patrones deterministas sobre los valores (horas, monedas, departamentos, metrica constante...).
  3. IA (Gemini) con el contexto completo: títulos, robots de conversión y migración, valores y el
     vocabulario de productos existentes. Siempre queda marcada para revisión.
"""

import glob
import json
import os
import re
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from core.product_csv import presentation_name
from core.product_specs import facts_from_notes, interpret_spec_value, load_specs

SKIP_COLUMNS = {"id", "file", "fecha_creacion", "fecha_modificacion", "observations", "robot"}
HOUR_RE = re.compile(r"^\s*\d{1,2}:\d{2}(\s*(hrs?|h))?\s*$", re.IGNORECASE)
DATE_TEXT_RE = re.compile(
    r"(lunes|martes|miércoles|miercoles|jueves|viernes|sábado|sabado|domingo|enero|febrero|marzo|abril|mayo|junio|"
    r"julio|agosto|septiembre|setiembre|octubre|noviembre|diciembre|\d{1,2}/\d{1,2}/\d{2,4}|\d{4}-\d{2}-\d{2})",
    re.IGNORECASE,
)
MONTHS = {"enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
          "setiembre", "octubre", "noviembre", "diciembre", "ene", "feb", "mar", "abr", "may", "jun",
          "jul", "ago", "sep", "oct", "nov", "dic"}
CURRENCIES = {"mn", "me", "usd", "us$", "bs", "bob", "ufv", "eur", "mvdol", "moneda nacional", "moneda extranjera"}
DEPARTMENTS = {"la paz", "santa cruz", "cochabamba", "oruro", "potosí", "potosi", "tarija", "chuquisaca",
               "sucre", "beni", "pando", "el alto"}
ENTITY_RE = re.compile(r"\b(s\.?\s?a\.?|ltda\.?|s\.?r\.?l\.?|ifd|cooperativa|banco|fondo|seguros?)\b", re.IGNORECASE)
UNIT_SUFFIX = {"mwh": "mwh", "usd/mwh": "usd_mwh", "us$/mwh": "usd_mwh", "bs": "bs", "bob": "bs", "usd": "us",
               "us$": "us", "%": "pct", "porcentaje": "pct", "ufv": "ufv", "kwh": "kwh", "gwh": "gwh",
               "toneladas": "tn", "tn": "tn", "unidades": "", "numero": "", "número": ""}

CONF_ORDER = {"alta": 3, "media": 2, "baja": 1}
AI_DEADLINE_SECONDS = 90
AI_PER_MODEL_TIMEOUT_SECONDS = 45
GENERIC_NAME_RE = re.compile(r"^(categoria|nivel|nv|columna|col|campo)_?\d+$")


def _ident(name: str) -> str:
    clean = re.sub(r"[^a-z0-9_]", "_", str(name or "").strip().lower()
                   .translate(str.maketrans("áéíóúñü", "aeiounu")))
    return re.sub(r"_+", "_", clean).strip("_")


def _base_code(report_code: str) -> str:
    return report_code.rsplit("_", 1)[0] if "_" in report_code else report_code


# ---------------------------------------------------------------------------
# 1. Vocabulario de productos existentes
# ---------------------------------------------------------------------------

_SELECT_RE = re.compile(r"select\s*=\s*\{(.*?)\}", re.S)
_PAIR_RE = re.compile(r"""["']([^"']+)["']\s*:\s*["']([^"']+)["']""")


def product_vocabulary(repo_paths: List[str]) -> Dict[str, Any]:
    """Lee el `select` de cada script de producto (models/product/<DB>/<D_...>.py) en V1/V2."""
    by_report: Dict[str, Dict[str, Any]] = {}
    pair_counts: Counter = Counter()
    for repo in repo_paths:
        if not repo:
            continue
        for path in glob.glob(os.path.join(repo, "models", "product", "*", "D_*.py")):
            code = os.path.splitext(os.path.basename(path))[0]
            try:
                text_ = open(path, encoding="utf-8", errors="ignore").read()
            except OSError:
                continue
            m = _SELECT_RE.search(text_)
            if not m:
                continue
            mapping = {src.strip(): dst.strip() for src, dst in _PAIR_RE.findall(m.group(1))}
            if not mapping:
                continue
            product = os.path.basename(os.path.dirname(path))
            by_report.setdefault(code, {"product": product, "mapping": mapping, "repo": repo})
            for src, dst in mapping.items():
                pair_counts[(src, dst)] += 1
    names = Counter(dst for (_s, dst), n in pair_counts.items() for _ in range(n))
    return {"by_report": by_report, "pair_counts": pair_counts, "names": names}


# ---------------------------------------------------------------------------
# 2. Patrones sobre los valores
# ---------------------------------------------------------------------------

def _col_profile(series: pd.Series) -> Dict[str, Any]:
    vals = [str(v).strip() for v in series.dropna().tolist() if str(v).strip() not in ("", "nan", "None")]
    distinct = list(dict.fromkeys(vals))
    return {"distinct": len(distinct), "samples": distinct[:10], "rows": len(vals), "values": vals}


def _share(values: List[str], pred) -> float:
    return sum(1 for v in values if pred(v)) / len(values) if values else 0.0


def _unit_suffix(unit: str) -> str:
    u = (unit or "").strip().lower()
    return UNIT_SUFFIX.get(u, _ident(u))


def _pattern_suggestion(col: str, prof: Dict[str, Any], df: pd.DataFrame) -> Optional[Dict[str, Any]]:
    c = col.lower()
    vals = prof["values"]
    low = [v.lower() for v in vals]
    distinct_low = {v.lower() for v in prof["samples"]} if prof["distinct"] <= 10 else set(low)

    if c == "fecha":
        return {"name": "tiempo", "alias": "Tiempo", "confidence": "alta",
                "reason": "La fecha del reporte siempre se publica como tiempo (Product_Base ordena y corta por tiempo)."}
    if c == "valor":
        metricas = df["metrica"].dropna().astype(str).str.strip().unique().tolist() if "metrica" in df else []
        units = df["unidad_metrica"].dropna().astype(str).str.strip().unique().tolist() if "unidad_metrica" in df else []
        if len(metricas) == 1:
            suffix = _unit_suffix(units[0]) if len(units) == 1 else ""
            name = _ident(f"{metricas[0]}_{suffix}" if suffix else metricas[0])
            unit_txt = f" ({units[0]})" if len(units) == 1 else ""
            return {"name": name, "alias": presentation_name(metricas[0]) + unit_txt, "confidence": "media",
                    "reason": f"La migración clasifica todo el valor como metrica='{metricas[0]}'{unit_txt}."}
        if len(metricas) > 1:
            pairs = (df[["metrica", "unidad_metrica"]].dropna().astype(str).drop_duplicates().values.tolist()
                     if "unidad_metrica" in df else [[m, ""] for m in metricas])
            facts = [_ident(f"{m}_{_unit_suffix(u)}" if _unit_suffix(u) else m) for m, u in pairs[:6]]
            return {"name": "valor", "alias": "Valor", "confidence": "baja",
                    "reason": f"Hay {len(metricas)} métricas ({', '.join(metricas[:4])}). Analyze publica UN hecho por "
                              f"métrica (pivot T2), ej.: {', '.join(facts)}. Hay que separarlos en transform_report."}
        return None
    if c in ("metrica", "unidad_metrica"):
        alias = "Métrica" if c == "metrica" else "Unidad"
        if prof["distinct"] <= 1:
            return {"name": c, "alias": alias, "confidence": "alta", "include": False,
                    "reason": f"Constante ('{prof['samples'][0] if prof['samples'] else ''}'): ya queda en el nombre del valor."}
        # Comparado con 114 cubos publicados: Analyze nunca publica metrica/unidad_metrica como columna;
        # cada métrica (con su unidad) pasa a ser un hecho propio, ej. 'Monto Bs', 'Precio Min Bs/Kg'.
        return {"name": c, "alias": alias, "confidence": "alta", "include": False,
                "reason": f"Varía ({', '.join(prof['samples'][:4])}): no se publica como columna; cada "
                          "métrica/unidad se vuelve un hecho propio (pivot T2) junto a valor."}
    if re.match(r"^nota\d+$", c):
        return {"name": _ident(col), "alias": presentation_name(col), "confidence": "alta", "include": False,
                "reason": "Nota al pie del documento (fuente, elaboración, aclaraciones): metadato, no una dimensión."}
    if c.startswith("titulo"):
        if prof["distinct"] <= 1:
            return {"name": _ident(col), "alias": presentation_name(col), "confidence": "alta", "include": False,
                    "reason": "Constante en la muestra: es el encabezado del documento, no una dimensión."}
        if _share(prof["samples"], lambda v: bool(DATE_TEXT_RE.search(v))) >= 0.8:
            return {"name": _ident(col), "alias": presentation_name(col), "confidence": "alta", "include": False,
                    "reason": "Es la fecha escrita en texto; ya está en tiempo."}
        return None
    if not vals:
        return {"name": _ident(col), "alias": presentation_name(col), "confidence": "alta", "include": False,
                "reason": "Vacía en la muestra."}
    if _share(vals, lambda v: bool(HOUR_RE.match(v))) >= 0.8:
        return {"name": "hora", "alias": "Hora", "confidence": "alta", "reason": "Valores con formato HH:MM."}
    if distinct_low and distinct_low <= MONTHS:
        return {"name": "mes_texto", "alias": "Mes", "confidence": "alta", "reason": "Nombres de meses."}
    if distinct_low and distinct_low <= CURRENCIES:
        return {"name": "moneda", "alias": "Moneda", "confidence": "alta",
                "reason": f"Códigos de moneda ({', '.join(sorted(distinct_low)[:4])})."}
    if distinct_low and len(distinct_low & DEPARTMENTS) >= max(2, int(len(distinct_low) * 0.7)):
        return {"name": "departamento", "alias": "Departamento", "confidence": "alta", "reason": "Departamentos de Bolivia."}
    if _share(prof["samples"], lambda v: bool(re.match(r"^\[\d+\]", v))) >= 0.5:
        return {"name": "cuenta", "alias": "Cuenta", "confidence": "media", "reason": "Códigos contables tipo [101]."}
    if _share(prof["samples"], lambda v: bool(ENTITY_RE.search(v))) >= 0.4:
        return {"name": "entidad", "alias": "Entidad", "confidence": "media", "reason": "Razones sociales (S.A., Ltda., Banco...)."}
    return None


# ---------------------------------------------------------------------------
# 3. Contexto para la IA
# ---------------------------------------------------------------------------

def _robot_context(report_code: str, repo_paths: List[str]) -> Dict[str, str]:
    base = _base_code(report_code)
    ctx = {"conversion": "", "migration": ""}
    for repo in repo_paths:
        if not repo:
            continue
        conv = os.path.join(repo, "models", "conversion", re.sub(r"^D_", "C_", base), f"{report_code}.py")
        mig = os.path.join(repo, "models", "migration", re.sub(r"^D_", "M_", base), f"{report_code}.py")
        if not ctx["conversion"] and os.path.isfile(conv):
            lines = open(conv, encoding="utf-8", errors="ignore").read().splitlines()
            keep = [ln.strip() for ln in lines if re.search(r"\b(nv\d|titulo\d|hora|fecha|valor|header|columns?)\b", ln, re.I)]
            ctx["conversion"] = "\n".join(keep[:45])
        if not ctx["migration"] and os.path.isfile(mig):
            ctx["migration"] = open(mig, encoding="utf-8", errors="ignore").read()[:3000]
    return ctx


def _extract_json(text_: str) -> Any:
    text_ = (text_ or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text_, re.S)
    if m:
        text_ = m.group(1)
    start = min([i for i in (text_.find("["), text_.find("{")) if i >= 0] or [0])
    return json.loads(text_[start:])


def _ai_suggestions(
    report_code: str,
    pending: List[str],
    profiles: Dict[str, Dict[str, Any]],
    decided: Dict[str, Dict[str, Any]],
    titles: Dict[str, List[str]],
    robots: Dict[str, str],
    vocabulary_names: List[str],
    api_key: str,
    on_log=None,
) -> Tuple[Dict[str, Dict[str, Any]], str, Optional[Dict[str, Any]]]:
    from core.agent_generator import AgentGenerator

    columns = {c: {"valores_distintos": profiles[c]["distinct"], "muestra": profiles[c]["samples"]} for c in pending}
    prompt = f"""Reporte {report_code}. Flujo DATAX: descarga -> conversión -> migración -> producto.
El producto lee la tabla de migración y necesita, para cada columna, un nombre de negocio en snake_case
(se usa en el `select` del producto y en la tabla database."<producto>") y un alias de presentación para
el cliente en Analyze (ej. "Tipo de Central", "Moneda").

Títulos del documento original:
{json.dumps(titles, ensure_ascii=False, indent=1)}

Fragmento del robot de CONVERSIÓN (cómo se arma cada nv):
{robots.get('conversion') or '(no disponible)'}

Robot de MIGRACIÓN (agrega metrica/unidad_metrica, docstring con la descripción del reporte):
{robots.get('migration') or '(no disponible)'}

Diccionario de transformaciones hecho por un externo (NO oficial, puede tener errores; úsalo como pista, no como verdad):
{robots.get('diccionario') or '(no disponible)'}

Columnas ya resueltas (no las cambies): {json.dumps({k: v['name'] for k, v in decided.items()}, ensure_ascii=False)}

Nombres que ya usa el equipo en otros productos (prefiere este vocabulario cuando encaje):
{', '.join(vocabulary_names[:80])}

Columnas a nombrar, con valores reales de la muestra:
{json.dumps(columns, ensure_ascii=False, indent=1)}

Reglas:
- Nombra lo que REPRESENTAN los valores (ej. "Sistema ZONGO (KEN)" -> central; "Inyección / Energía (Mwh)" -> variable), no la posición.
- Si una columna es constante, es un encabezado o una fecha en texto, marca "incluir": false.
- No repitas nombres. No uses: id, robot, tiempo, fecha_creacion, fecha_modificacion, observations.
- "confianza": "media" si los valores lo dejan claro, "baja" si es una suposición.
Responde SOLO un JSON: [{{"columna": "nv1", "nombre": "central", "alias": "Central", "incluir": true,
"confianza": "media", "motivo": "frase corta"}}]"""

    gen = AgentGenerator(api_key=api_key)
    # Nombrar columnas es una respuesta corta: no esperar los 4 min de una generación de robot.
    gen.CALL_DEADLINE_SECONDS = AI_DEADLINE_SECONDS
    gen.PER_MODEL_TIMEOUT_SECONDS = AI_PER_MODEL_TIMEOUT_SECONDS
    gen.on_log = on_log
    ok, answer = gen._call_gemini(prompt, "Eres analista de datos de DATAX. Respondes solo JSON válido.")
    if not ok:
        return {}, f"IA no disponible: {answer[:160]}", None
    try:
        items = _extract_json(answer)
    except Exception:
        return {}, "La IA respondió algo que no es JSON; se ignoró.", gen.last_token_usage
    result = {}
    for it in items if isinstance(items, list) else []:
        col = str(it.get("columna", "")).strip()
        if col not in pending:
            continue
        conf = str(it.get("confianza", "baja")).lower()
        result[col] = {
            "name": _ident(it.get("nombre") or col),
            "alias": str(it.get("alias") or presentation_name(it.get("nombre") or col)).strip(),
            "include": bool(it.get("incluir", True)),
            "confidence": "media" if conf in ("alta", "media") else "baja",  # la IA nunca queda como "alta"
            "reason": str(it.get("motivo", "")).strip()[:200],
        }
    model = (gen.last_token_usage or {}).get("model", "Gemini")
    return result, f"IA ({model}) nombró {len(result)} de {len(pending)} columna(s).", gen.last_token_usage


# ---------------------------------------------------------------------------
# Orquestación
# ---------------------------------------------------------------------------

def suggest_column_names(
    report_code: str,
    df_sample: pd.DataFrame,
    repo_paths: List[str],
    use_ai: bool = True,
    api_key: str = "",
    specs: Optional[Dict[str, Dict[str, Any]]] = None,
    dictionary: Optional[Dict[str, Any]] = None,
    published: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Devuelve una sugerencia por columna de la tabla de migración: nombre, alias, si se incluye,
    de dónde salió y con qué confianza."""
    report_code = (report_code or "").strip()
    cols = [c for c in df_sample.columns if str(c).lower() not in SKIP_COLUMNS]
    profiles = {c: _col_profile(df_sample[c]) for c in cols}
    vocab = product_vocabulary(repo_paths)
    suggestions: Dict[str, Dict[str, Any]] = {}
    published_notes: Dict[str, str] = {}

    # 0. Lo publicado para el cubo en DB_DATA_CORE (herramienta interna donde se procesan los cubos), emparejado por VALORES
    if published and published.get("ok"):
        for c in cols:
            m = (published.get("matches") or {}).get(c)
            pv = (published.get("pivots") or {}).get(c)
            if m:
                pub = m["published"]
                ex = "; ".join(f"'{a}' -> '{b}'" for a, b in (m.get("examples") or [])[:2])
                suggestions[c] = {"name": _ident(pub), "alias": pub, "origin": "DB_DATA_CORE (publicado)",
                                  "confidence": "alta" if m["containment"] >= 0.8 else "media",
                                  "reason": f"DB_DATA_CORE publica sus valores en la columna '{pub}' "
                                            f"({round(m['containment'] * 100)}% de los valores coinciden). {ex}".strip()}
            elif pv:
                vals = ", ".join(f"'{v}' -> {hs[0]}" for v, hs in list(pv["values_in_headers"].items())[:3])
                suggestions[c] = {"name": _ident(c), "alias": presentation_name(c), "include": False,
                                  "origin": "DB_DATA_CORE (publicado)", "confidence": "alta",
                                  "reason": f"Pivot (T2): en DB_DATA_CORE sus valores son columnas de hecho ({vals})."}
            elif c.lower() == "valor":
                facts = [f for f in (published.get("facts") or {}).get("columns", [])
                         if f.get("factor") is not None and f.get("agreement", 0) >= 0.8]
                same = [f for f in facts if f.get("factor_label", "").startswith("igual")]

                def _fact_txt(f):
                    flt = f.get("filter") or {}
                    where = " con " + ", ".join(f"{k}='{v}'" for k, v in flt.items()) if flt else ""
                    return f"{f['published']} = valor{where} {f['factor_label']}"
                others = "; ".join(_fact_txt(f) for f in facts if f not in same[:1])
                if any(str(f.get("factor")).startswith("fx_") for f in facts):
                    others += (" — el US$ usa el tipo de cambio de cada fecha, no 6.86 fijo: activa "
                               "'Incluir plantilla CurrencyExchange' en el producto")
                if same:
                    pub = same[0]["published"]
                    suggestions[c] = {"name": _ident(pub), "alias": pub, "origin": "DB_DATA_CORE (publicado)",
                                      "confidence": "alta",
                                      "reason": f"{_fact_txt(same[0])} en DB_DATA_CORE ({round(same[0]['agreement'] * 100)}% de "
                                                f"las filas cruzadas coinciden)." + (f" Otros hechos: {others}." if others else "")}
                elif others:
                    published_notes[c] = f"DB_DATA_CORE: {others}."
            elif re.match(r"^(nv|nivel)\d+$", c.lower()):
                # Nivel de jerarquía que no sale en el CSV (ej. nv1='Destino' constante: en Analyze es el nombre de la
                # jerarquía, 'Destino Nv1/Nv2'). Se GUARDA en la tabla para que el producto tenga la misma estructura
                # que la data antigua de Analyze (se unirán), pero se oculta en el CSV.
                suggestions[c] = {"name": _ident(c), "alias": presentation_name(c), "include": True, "csv_hidden": True,
                                  "origin": "DB_DATA_CORE (publicado)", "confidence": "media",
                                  "reason": "DB_DATA_CORE no publica una columna con estos valores (suele ser el nombre de la "
                                            "jerarquía): se guarda en la tabla del producto pero se oculta en el CSV. "
                                            "Revisa si es un catálogo (T9) o un pivot."}
            elif c.lower() not in ("fecha",):
                # Medido en 114 cubos: lo que Analyze no publica casi siempre se excluye (títulos, agrupadores).
                # Puede ser también una recodificación T9 (códigos -> nombres): por eso queda en "media".
                suggestions[c] = {"name": _ident(c), "alias": presentation_name(c), "include": False,
                                  "origin": "DB_DATA_CORE (publicado)",
                                  "confidence": "alta" if re.match(r"^(titulo\d+|metrica|unidad_metrica)$", c.lower()) else "media",
                                  "reason": "DB_DATA_CORE no publica ninguna columna con estos valores: se excluye. "
                                            "Revisa si en realidad es un catálogo (T9) o un pivot."}

    # 1. Mismo reporte o reporte hermano en un producto existente
    spec = (specs if specs is not None else load_specs()).get(report_code)
    exact = vocab["by_report"].get(report_code)
    if exact and all(GENERIC_NAME_RE.match(_ident(d)) or _ident(d) in ("tiempo",) for d in exact["mapping"].values()
                     if _ident(d) not in ("tiempo", "valor", "monto")):
        # Un producto que solo usa nombres genéricos (categoria_1, nivel_2...) no es una decisión de nombres
        generic_product = exact["product"]
    else:
        generic_product = None
    # Hermano = mismo documento Y mismo producto (un boletín como el 447 tiene decenas de tablas distintas)
    same_product = {exact["product"]} if exact else set()
    if spec and spec.get("db_code"):
        same_product.add(spec["db_code"])
    siblings = [
        (code, info) for code, info in vocab["by_report"].items()
        if code != report_code and _base_code(code) == _base_code(report_code) and info["product"] in same_product
    ]
    col_ids = {_ident(c) for c in cols}
    for c in cols:
        if c in suggestions:  # ya lo decidió lo publicado en Analyze
            if exact and c in exact["mapping"] and _ident(exact["mapping"][c]) != suggestions[c]["name"]:
                suggestions[c]["reason"] += f" (El producto {exact['product']} usa '{exact['mapping'][c]}' en su tabla.)"
            continue
        if exact and c in exact["mapping"]:
            dst = exact["mapping"][c]
            if generic_product or GENERIC_NAME_RE.match(_ident(dst)):
                continue
            suggestions[c] = {"name": _ident(dst), "alias": presentation_name(dst), "origin": "producto existente",
                              "confidence": "alta",
                              "reason": f"El producto {exact['product']} ya usa {c} -> {dst} para este mismo reporte."}
            continue
        if exact and not generic_product and set(exact["mapping"]) & col_ids:
            # El producto real no selecciona esta columna: no la publica
            suggestions[c] = {"name": _ident(c), "alias": presentation_name(c), "include": False,
                              "origin": "producto existente", "confidence": "alta",
                              "reason": f"El producto {exact['product']} no la incluye en su select."}
            continue
        for code, info in siblings:
            if c in info["mapping"] and not GENERIC_NAME_RE.match(_ident(info["mapping"][c])):
                dst = info["mapping"][c]
                suggestions[c] = {"name": _ident(dst), "alias": presentation_name(dst), "origin": "reporte hermano",
                                  "confidence": "alta",
                                  "reason": f"{info['product']} usa {c} -> {dst} en {code} (mismo producto y documento)."}
                break

    # 1b. Especificación de diseño del equipo (Excel importado, ej. hoja APS)
    spec_notes: Dict[str, str] = {}
    spec_facts = facts_from_notes(spec["notes"]) if spec else []
    if spec and spec.get("mapping"):
        for c in cols:
            text_ = spec["mapping"].get(_ident(c))
            if not text_:
                continue
            info = interpret_spec_value(text_)
            if c in suggestions:  # ya hay producto real: la especificación solo se muestra como nota
                if info.get("name") and info["name"] != suggestions[c]["name"]:
                    suggestions[c]["reason"] += f" (La especificación decía '{text_}'.)"
                continue
            if info.get("include") is False:
                suggestions[c] = {"name": _ident(c), "alias": presentation_name(c), "include": False,
                                  "origin": "especificación", "confidence": "alta", "reason": info["reason"]}
            elif info.get("name"):
                name = info["name"]
                if c.lower() == "valor" and spec_facts:
                    name = next((f for f in spec_facts if f.startswith(name)), spec_facts[0])
                    info["reason"] += f" Hechos de la especificación: {', '.join(spec_facts)}."
                suggestions[c] = {"name": name, "alias": info.get("alias") or presentation_name(name),
                                  "origin": "especificación",
                                  "confidence": "media" if info.get("instruction") or info.get("derived") else "alta",
                                  "reason": info["reason"]}
            else:  # pregunta abierta o instrucción sin nombre: lo resuelven las otras fuentes
                spec_notes[c] = info.get("reason", text_)

    # 1c. Diccionario de Transformaciones (plan maestro de cubos + T1..T16)
    from core.transform_dictionary import column_hints, report_dictionary, report_notes
    rd = report_dictionary(report_code, dictionary)
    dict_notes: List[str] = report_notes(rd) if rd else []
    if rd:
        for c, hint in column_hints(rd, cols).items():
            if c in suggestions:
                if hint.get("name") and hint["name"] != suggestions[c]["name"] and suggestions[c].get("include", True):
                    suggestions[c]["reason"] += f" (El diccionario de transformaciones la llama '{hint['alias']}'.)"
                continue
            if hint.get("include") is False:
                suggestions[c] = {"name": _ident(c), "alias": presentation_name(c), "include": False,
                                  "origin": "diccionario (no oficial)", "confidence": hint["confidence"], "reason": hint["reason"]}
            else:
                suggestions[c] = {"name": hint["name"], "alias": hint["alias"], "origin": "diccionario (no oficial)",
                                  "confidence": hint["confidence"], "reason": hint["reason"]}

    # 2. Patrones
    for c in cols:
        if c in suggestions:
            continue
        sug = _pattern_suggestion(c, profiles[c], df_sample)
        if not sug and not re.match(r"^(titulo|nv|nivel|col|columna)_?\d+$", c.lower()):
            # La migración ya le puso un nombre de negocio (ej. producto, embarque, corredor_de_seguros)
            sug = {"name": _ident(c), "alias": presentation_name(c), "confidence": "media",
                   "reason": "La tabla de migración ya le da este nombre de negocio."}
        if sug:
            sug["origin"] = "patrón"
            suggestions[c] = sug

    # 3. IA para lo que falte
    pending = [c for c in cols if c not in suggestions]
    ai_status = "No hizo falta: todas las columnas se resolvieron con productos existentes o patrones."
    usage = None
    if pending and use_ai and api_key:
        titles = {c: profiles[c]["samples"][:3] for c in cols if c.lower().startswith("titulo")}
        robots = _robot_context(report_code, repo_paths)
        names = [n for n, _ in vocab["names"].most_common(120)]
        if rd:
            robots["diccionario"] = (f"Cubo {rd['cube']} ({rd['name']}). Transformaciones: "
                                     + "; ".join(f"{t['code']} {t['title']}" for t in rd["transform_info"])
                                     + "\n" + "\n".join(dict_notes[:12]))
        ai, ai_status, usage = _ai_suggestions(report_code, pending, profiles, suggestions, titles, robots, names, api_key)
        for c, sug in ai.items():
            sug["origin"] = "IA"
            suggestions[c] = sug
    elif pending and use_ai and not api_key:
        ai_status = "Sin GEMINI_API_KEY: las columnas pendientes quedan con nombre genérico."
    elif pending:
        ai_status = "IA desactivada: las columnas pendientes quedan con nombre genérico."

    # Resto: nombre genérico, para que el usuario lo complete
    generic_n = 0
    for c in cols:
        if c not in suggestions:
            generic_n += 1
            i = generic_n
            suggestions[c] = {"name": f"categoria_{i}", "alias": f"Categoria {i}", "origin": "sin sugerencia",
                              "confidence": "baja", "reason": "Ninguna fuente lo identificó: complétalo a mano."}

    for c, note in published_notes.items():
        if c in suggestions:
            suggestions[c]["reason"] = f"{suggestions[c]['reason']} | {note}"
            if suggestions[c].get("include", True) and CONF_ORDER.get(suggestions[c]["confidence"], 1) > CONF_ORDER["media"]:
                suggestions[c]["confidence"] = "media"

    for c, note in spec_notes.items():
        suggestions[c]["reason"] = f"{suggestions[c]['reason']} | Especificación: {note}"
        if CONF_ORDER.get(suggestions[c]["confidence"], 1) > CONF_ORDER["media"]:
            suggestions[c]["confidence"] = "media"

    # Nombres únicos entre las columnas incluidas
    used: Counter = Counter()
    out = []
    for c in cols:
        s = suggestions[c]
        s.setdefault("include", True)
        if s["include"]:
            used[s["name"]] += 1
            if used[s["name"]] > 1:
                s["name"] = f"{s['name']}_{used[s['name']]}"
                s["reason"] += " (renombrada para no repetir)"
        out.append({"src": c, **s, "samples": profiles[c]["samples"][:5], "distinct": profiles[c]["distinct"]})

    return {
        "report_code": report_code,
        "suggestions": out,
        "ai_status": ai_status,
        "token_usage": usage,
        "spec": {
            "db_code": spec.get("db_code"), "report_name": spec.get("report_name"), "sheet": spec.get("sheet"),
            "facts": spec_facts, "notes": spec.get("notes", [])[:20],
        } if spec else None,
        "dictionary": {
            "cube": rd["cube"], "name": rd["name"], "db_code": rd["db_code"], "status": rd["status"],
            "fuente": rd["fuente"], "transforms": rd["transform_info"], "notes": dict_notes[:25],
        } if rd else None,
        "published": {
            "cube": published["dataset"]["cube"], "dataset_id": published["dataset"]["id"],
            "name": published["dataset"]["name"], "headers": published["dataset"]["headers"],
            "rows": published["dataset"]["rows"], "time_headers": published.get("time_headers"),
            "unmatched": published.get("published_unmatched"),
            "facts": (published.get("facts") or {}).get("columns", []),
            "facts_message": (published.get("facts") or {}).get("message"),
            "currency_exchange": any(str(f.get("factor")).startswith("fx_") and f.get("agreement", 0) >= 0.8
                                     for f in (published.get("facts") or {}).get("columns", [])),
        } if published and published.get("ok") else None,
        "sources_used": {
            "especificacion": bool(spec),
            "diccionario": rd["cube"] if rd else None,
            "producto_existente": exact["product"] if exact else None,
            "reportes_hermanos": [code for code, _ in siblings][:5],
            "productos_escaneados": len(vocab["by_report"]),
        },
    }


def remap_rules(rules: List[str], rename: Dict[str, str]) -> List[str]:
    """Traduce las reglas del perfilador (escritas con los nombres viejos) a los nombres nuevos."""
    # Dos fases (marcador intermedio) para que a->b y b->c no terminen encadenados en a->c
    pairs = [(old, dst) for old, dst in rename.items() if old != dst]
    out = []
    for rule in rules or []:
        new = rule
        for i, (old, _dst) in enumerate(pairs):
            new = new.replace(f"'orden_{old}'", f"'\x00O{i}\x00'").replace(f"'{old}'", f"'\x00N{i}\x00'")
        for i, (_old, dst) in enumerate(pairs):
            new = new.replace(f"\x00O{i}\x00", f"orden_{dst}").replace(f"\x00N{i}\x00", dst)
        out.append(new)
    return out
