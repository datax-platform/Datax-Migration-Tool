"""Centralized Gemini API token usage and estimated USD cost tracker."""

import json
import os
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

_LOCK = threading.Lock()
_DEFAULT_STORE_PATH = os.path.join("output", "gemini_token_usage.json")
_MAX_HISTORY = 200


def estimate_gemini_cost_usd(
    model_name: str,
    prompt_tokens: int,
    completion_tokens: int,
    thoughts_tokens: int = 0,
) -> float:
    """
    Estima el costo en USD según tarifas públicas estándar de Google Gemini API (por 1M de tokens).
    Los tokens de razonamiento (thoughts) se cobran a tarifa de salida junto con completion_tokens.
    """
    low = (model_name or "").lower()
    if "lite" in low:
        in_per_m, out_per_m = 0.10, 0.40
    elif "2.0-flash" in low:
        in_per_m, out_per_m = 0.10, 0.40
    elif "pro" in low:
        in_per_m, out_per_m = 1.25, 10.00
    else:
        # Gemini 2.5 / 3.x Flash y modelos Flash estándar
        in_per_m, out_per_m = 0.30, 2.50

    billable_out = max(int(completion_tokens or 0), 0) + max(int(thoughts_tokens or 0), 0)
    billable_in = max(int(prompt_tokens or 0), 0)
    cost = (billable_in / 1_000_000.0) * in_per_m + (billable_out / 1_000_000.0) * out_per_m
    return round(cost, 6)


def _empty_bucket() -> Dict[str, Any]:
    return {
        "calls": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "thoughts_tokens": 0,
        "total_tokens": 0,
        "cost_usd": 0.0,
    }


def _default_state() -> Dict[str, Any]:
    return {
        "totals": {
            "overall": _empty_bucket(),
            "by_module": {
                "migration": _empty_bucket(),
                "autogenerate": _empty_bucket(),
                "monitor": _empty_bucket(),
            },
            "by_model": {},
        },
        "history": [],
    }


def _load_state(store_path: str = _DEFAULT_STORE_PATH) -> Dict[str, Any]:
    if not os.path.isfile(store_path):
        return _default_state()
    try:
        with open(store_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or "totals" not in data:
            return _default_state()
        return data
    except Exception:
        return _default_state()


def _save_state(state: Dict[str, Any], store_path: str = _DEFAULT_STORE_PATH) -> None:
    parent = os.path.dirname(store_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(store_path, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


def extract_usage_from_response(resp_json: Dict[str, Any], model: str = "") -> Dict[str, Any]:
    """Extracts token counts from a Gemini generateContent JSON response."""
    meta = (resp_json or {}).get("usageMetadata") or {}
    prompt_tokens = int(meta.get("promptTokenCount") or 0)
    completion_tokens = int(meta.get("candidatesTokenCount") or 0)
    thoughts_tokens = int(meta.get("thoughtsTokenCount") or 0)
    total_tokens = int(meta.get("totalTokenCount") or (prompt_tokens + completion_tokens + thoughts_tokens))
    return {
        "model": model or "gemini",
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "thoughts_tokens": thoughts_tokens,
        "total_tokens": total_tokens,
    }


def _add_to_bucket(bucket: Dict[str, Any], usage: Dict[str, Any]) -> None:
    bucket["calls"] = int(bucket.get("calls", 0)) + 1
    bucket["prompt_tokens"] = int(bucket.get("prompt_tokens", 0)) + int(usage.get("prompt_tokens", 0))
    bucket["completion_tokens"] = int(bucket.get("completion_tokens", 0)) + int(usage.get("completion_tokens", 0))
    bucket["thoughts_tokens"] = int(bucket.get("thoughts_tokens", 0)) + int(usage.get("thoughts_tokens", 0))
    bucket["total_tokens"] = int(bucket.get("total_tokens", 0)) + int(usage.get("total_tokens", 0))
    bucket["cost_usd"] = round(float(bucket.get("cost_usd", 0.0)) + float(usage.get("cost_usd", 0.0)), 6)


def record_token_usage(
    module: str,
    action: str,
    usage: Optional[Dict[str, Any]],
    report_code: str = "",
    store_path: str = _DEFAULT_STORE_PATH,
) -> Optional[Dict[str, Any]]:
    """Persists a Gemini API token usage event and updates module/model aggregates."""
    if not usage:
        return None

    clean_module = (module or "other").strip().lower()
    model_name = str(usage.get("model") or "gemini").strip()
    p_tok = int(usage.get("prompt_tokens") or 0)
    c_tok = int(usage.get("completion_tokens") or 0)
    t_tok = int(usage.get("thoughts_tokens") or 0)
    tot_tok = int(usage.get("total_tokens") or 0)
    # Si thoughts_tokens viene en 0 pero total > prompt + completion, deducir razonamiento
    effective_thoughts = max(t_tok, tot_tok - p_tok - c_tok, 0)
    cost_usd = estimate_gemini_cost_usd(model_name, p_tok, c_tok, effective_thoughts)

    event = {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "module": clean_module,
        "action": action,
        "report_code": report_code or "",
        "model": model_name,
        "prompt_tokens": p_tok,
        "completion_tokens": c_tok,
        "thoughts_tokens": effective_thoughts,
        "total_tokens": tot_tok,
        "cost_usd": cost_usd,
    }

    with _LOCK:
        state = _load_state(store_path)
        totals = state.setdefault("totals", {})
        overall = totals.setdefault("overall", _empty_bucket())
        by_module = totals.setdefault("by_module", {})
        by_model = totals.setdefault("by_model", {})

        _add_to_bucket(overall, event)
        if clean_module not in by_module:
            by_module[clean_module] = _empty_bucket()
        _add_to_bucket(by_module[clean_module], event)

        if model_name not in by_model:
            by_model[model_name] = _empty_bucket()
        _add_to_bucket(by_model[model_name], event)

        history: List[Dict[str, Any]] = state.setdefault("history", [])
        history.insert(0, event)
        state["history"] = history[:_MAX_HISTORY]

        _save_state(state, store_path)

    return event


def _ensure_bucket_cost(bucket: Dict[str, Any], default_model: str = "gemini-flash") -> Dict[str, Any]:
    if "cost_usd" not in bucket:
        p = int(bucket.get("prompt_tokens") or 0)
        c = int(bucket.get("completion_tokens") or 0)
        tot = int(bucket.get("total_tokens") or 0)
        th = max(int(bucket.get("thoughts_tokens") or 0), tot - p - c, 0)
        bucket["cost_usd"] = estimate_gemini_cost_usd(default_model, p, c, th)
    return bucket


def get_token_usage_summary(limit: int = 50, store_path: str = _DEFAULT_STORE_PATH) -> Dict[str, Any]:
    """Returns aggregated Gemini token usage totals, USD cost estimates, and recent history."""
    with _LOCK:
        state = _load_state(store_path)
    totals = state.get("totals") or _default_state()["totals"]
    by_module = totals.get("by_module") or {}
    by_module.setdefault("migration", _empty_bucket())
    by_module.setdefault("autogenerate", _empty_bucket())
    by_module.setdefault("monitor", _empty_bucket())

    overall = _ensure_bucket_cost(dict(totals.get("overall") or _empty_bucket()))
    for k, b in list(by_module.items()):
        by_module[k] = _ensure_bucket_cost(dict(b))

    by_model = {}
    for m_name, b in (totals.get("by_model") or {}).items():
        by_model[m_name] = _ensure_bucket_cost(dict(b), default_model=m_name)

    history_out = []
    for ev in (state.get("history") or [])[:limit]:
        ev_copy = dict(ev)
        if "cost_usd" not in ev_copy:
            p = int(ev_copy.get("prompt_tokens") or 0)
            c = int(ev_copy.get("completion_tokens") or 0)
            tot = int(ev_copy.get("total_tokens") or 0)
            th = max(int(ev_copy.get("thoughts_tokens") or 0), tot - p - c, 0)
            ev_copy["cost_usd"] = estimate_gemini_cost_usd(ev_copy.get("model", ""), p, c, th)
        history_out.append(ev_copy)

    return {
        "success": True,
        "totals": {
            "overall": overall,
            "by_module": by_module,
            "by_model": by_model,
        },
        "history": history_out,
    }


def reset_token_usage(store_path: str = _DEFAULT_STORE_PATH) -> Dict[str, Any]:
    """Resets all persisted Gemini token counters and history."""
    with _LOCK:
        state = _default_state()
        _save_state(state, store_path)
    return {"success": True, **state}
