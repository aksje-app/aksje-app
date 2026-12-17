"""Candidate selection, evidence, and scoring shared by the analysis views."""
from __future__ import annotations

from datetime import datetime
import re

import pandas as pd
import streamlit as st

from analyst import get_analyst_trend
from banner_tools import normalize_user_ticker, parse_manual_tickers
from earnings import get_earnings
from security_metadata import infer_security_listing, resolve_security_metadata
from settings_store import load_settings, save_settings
from universe_engine import resolve_universe_tickers
from market_climate_engine import load_latest_market_climate_snapshot


try:
    from insider import get_insider_data
except ImportError:
    try:
        from insider import get_insider_signal as get_insider_data
    except ImportError:
        def get_insider_data(ticker, months=6):
            return {
                "score": 0.50,
                "label": "Ingen insiderdata",
                "buy_shares": 0,
                "sell_shares": 0,
                "buy_count": 0,
                "sell_count": 0,
                "transactions": 0,
                "latest_transactions": [],
                "latest_type": "NONE",
                "latest_date": None,
                "error": "Insider-modul kunne ikke lastes",
            }
try:
    from fmp_signals import fetch_fmp_signal_packet, fmp_api_status, fmp_candidate_tickers
except Exception:
    def fetch_fmp_signal_packet(ticker):
        return {"ticker": ticker, "enabled": False, "status": "FMP-modul kunne ikke lastes"}

    def fmp_api_status():
        return {"provider": "Financial Modeling Prep stable API", "has_key": False, "endpoints": []}

    def fmp_candidate_tickers(market="Alle", limit=250):
        return []


def _ai_candidate_dedupe_tickers_v1864l(values) -> list[str]:
    out, seen = [], set()
    for raw in values or []:
        ticker = normalize_user_ticker(raw)
        if ticker and ticker not in seen:
            seen.add(ticker)
            out.append(ticker)
    return out


AI_CANDIDATE_FMP_SOURCE_LABEL_V1864Y = "FMP live"


AI_CANDIDATE_SOURCE_OPTIONS_V1864Q = ["Marked", AI_CANDIDATE_FMP_SOURCE_LABEL_V1864Y, "Finansavisen", "Oljefond/NBIM", "Folketrygdfondet", "Manuell liste"]


AI_CANDIDATE_IMPORT_SOURCES_V1864Q = ["Finansavisen", "Oljefond/NBIM", "Folketrygdfondet"]


AI_CANDIDATE_HORIZON_OPTIONS_V1864S = ["1-3 mnd", "1-6 mnd", "3-12 mnd"]


AI_CANDIDATE_EVALUATION_SETTINGS_KEY_V1864Q = "ai_candidate_evaluation_settings_v1864q"


AI_CANDIDATE_EVALUATION_DEFAULTS_V1864Q = {
    "profile_name": "Standard 1-6 mnd",
    "horizon": "1-6 mnd",
    "relative_strength_weight": 25,
    "estimate_revision_weight": 25,
    "insider_buy_weight": 20,
    "growth_weight": 15,
    "technical_trend_weight": 15,
    "market_score_weight": 1.10,
    "finansavisen_bonus": 0.20,
    "nbim_bonus": 0.15,
    "folketrygdfondet_bonus": 0.15,
    "multi_source_bonus": 0.15,
    "medium_risk_penalty": 0.15,
    "high_risk_penalty": 0.45,
    "hard_guard_score_cap": 6.10,
    "hard_guard_penalty": 0.50,
    "strong_threshold": 7.40,
    "consider_threshold": 6.30,
    "wait_threshold": 5.20,
    "alert_threshold": 7.50,
    "min_confidence_for_strong": 60,
    "require_above_200dma": True,
    "warn_below_50dma": True,
    "warn_high_debt": True,
    "max_debt_to_equity": 150,
    "warn_falling_growth": True,
    "warn_weak_liquidity": True,
    "min_avg_volume": 50000,
    "warn_stale_data": True,
    "stale_data_days": 7,
    "warn_single_signal": True,
    "signal_positive_threshold": 6.50,
    "source_full_bonus_days": 45,
    "source_partial_bonus_days": 120,
    "source_partial_bonus_factor": 0.35,
    "old_source_penalty": 0.20,
    "exclude_old_sources_from_multi_bonus": True,
    "source_support_mode": "Vis som info",
    "market_climate_mode": "Bruk i score",
    "market_climate_score_weight": 0.45,
    "market_climate_cap_enabled": True,
    "market_climate_cap_threshold": 45,
    "market_climate_low_score_cap": 7.20,
    "market_climate_warn_missing": True,
    "active_core_signals": ["Momentum / relativ styrke", "Estimatløft", "Innsider / eiertrykk"],
    "special_search": "Ingen",
    "search_momentum_weight": 50,
    "search_estimate_weight": 30,
    "search_insider_weight": 20,
}


AI_CANDIDATE_HORIZON_DEFAULTS_V1864S = {
    "1-3 mnd": {
        "profile_name": "Standard 1-3 mnd",
        "horizon": "1-3 mnd",
        "relative_strength_weight": 30,
        "estimate_revision_weight": 25,
        "insider_buy_weight": 20,
        "growth_weight": 10,
        "technical_trend_weight": 15,
        "market_score_weight": 1.15,
        "finansavisen_bonus": 0.20,
        "nbim_bonus": 0.10,
        "folketrygdfondet_bonus": 0.10,
        "multi_source_bonus": 0.15,
        "source_full_bonus_days": 21,
        "source_partial_bonus_days": 75,
        "source_partial_bonus_factor": 0.30,
        "old_source_penalty": 0.25,
        "strong_threshold": 7.45,
        "consider_threshold": 6.35,
        "wait_threshold": 5.25,
    },
    "1-6 mnd": {
        "profile_name": "Standard 1-6 mnd",
        "horizon": "1-6 mnd",
    },
    "3-12 mnd": {
        "profile_name": "Standard 3-12 mnd",
        "horizon": "3-12 mnd",
        "relative_strength_weight": 25,
        "estimate_revision_weight": 25,
        "insider_buy_weight": 15,
        "growth_weight": 20,
        "technical_trend_weight": 15,
        "market_score_weight": 1.05,
        "finansavisen_bonus": 0.15,
        "nbim_bonus": 0.20,
        "folketrygdfondet_bonus": 0.20,
        "multi_source_bonus": 0.15,
        "source_full_bonus_days": 90,
        "source_partial_bonus_days": 210,
        "source_partial_bonus_factor": 0.40,
        "old_source_penalty": 0.10,
        "strong_threshold": 7.35,
        "consider_threshold": 6.25,
        "wait_threshold": 5.15,
    },
}


AI_CANDIDATE_CORE_SIGNALS_V1864T = {
    "Momentum / relativ styrke": "momentum",
    "Estimatløft": "estimate",
    "Innsider / eiertrykk": "insider",
}


AI_CANDIDATE_CORE_SIGNAL_DEFAULT_LABELS_V1864T = list(AI_CANDIDATE_CORE_SIGNALS_V1864T.keys())


AI_CANDIDATE_SPECIAL_SEARCH_OPTIONS_V1864T = [
    "Ingen",
    "Resultatsjokk",
    "52-ukers breakout",
    "Volumbrudd",
    "Vekstakselerasjon",
    "Sektorleder",
    "Short squeeze",
    "Katalysator-klynge",
]


AI_CANDIDATE_SPECIAL_SEARCH_WEIGHTS_V1864T = {
    "Resultatsjokk": {"result_shock": 55, "estimate": 25, "momentum": 20},
    "52-ukers breakout": {"momentum": 60, "technical": 25, "volume": 15},
    "Volumbrudd": {"volume": 55, "momentum": 35, "technical": 10},
    "Vekstakselerasjon": {"growth": 55, "estimate": 30, "momentum": 15},
    "Sektorleder": {"sector_leader": 60, "momentum": 30, "technical": 10},
    "Short squeeze": {"short_squeeze": 55, "volume": 25, "momentum": 20},
    "Katalysator-klynge": {"momentum": 35, "estimate": 25, "insider": 20, "growth": 10, "volume": 10},
}


AI_CANDIDATE_SOURCE_SUPPORT_MODES_V1864U = ["Ingen", "Vis som info", "Bruk som støtte i score"]


AI_CANDIDATE_MARKET_CLIMATE_MODES_V1865 = ["Av", "Vis som info", "Bruk i score"]


AI_CANDIDATE_CORE_WEIGHT_DEFAULTS_V1864T = {
    ("momentum",): {"momentum": 100, "estimate": 0, "insider": 0},
    ("estimate",): {"momentum": 0, "estimate": 100, "insider": 0},
    ("insider",): {"momentum": 0, "estimate": 0, "insider": 100},
    ("estimate", "momentum"): {"momentum": 55, "estimate": 45, "insider": 0},
    ("insider", "momentum"): {"momentum": 65, "estimate": 0, "insider": 35},
    ("estimate", "insider"): {"momentum": 0, "estimate": 60, "insider": 40},
    ("estimate", "insider", "momentum"): {"momentum": 50, "estimate": 30, "insider": 20},
}


def _ai_candidate_core_signal_keys_v1864t(labels_or_keys=None) -> list[str]:
    raw_items = labels_or_keys if isinstance(labels_or_keys, (list, tuple, set)) else [labels_or_keys]
    out: list[str] = []
    reverse = {value: value for value in AI_CANDIDATE_CORE_SIGNALS_V1864T.values()}
    reverse.update({label: key for label, key in AI_CANDIDATE_CORE_SIGNALS_V1864T.items()})
    for raw in raw_items or []:
        key = reverse.get(str(raw or "").strip())
        if key and key not in out:
            out.append(key)
    return out or ["momentum", "estimate", "insider"]


def _ai_candidate_core_signal_labels_v1864t(keys_or_labels=None) -> list[str]:
    keys = _ai_candidate_core_signal_keys_v1864t(keys_or_labels)
    labels_by_key = {key: label for label, key in AI_CANDIDATE_CORE_SIGNALS_V1864T.items()}
    return [labels_by_key.get(key, key) for key in keys]


def _ai_candidate_default_core_weights_v1864t(keys_or_labels=None) -> dict[str, int]:
    keys = tuple(sorted(_ai_candidate_core_signal_keys_v1864t(keys_or_labels)))
    return dict(AI_CANDIDATE_CORE_WEIGHT_DEFAULTS_V1864T.get(keys, AI_CANDIDATE_CORE_WEIGHT_DEFAULTS_V1864T[("estimate", "insider", "momentum")]))


def _ai_candidate_special_search_v1864t(config: dict | None = None) -> str:
    text = str((config or {}).get("special_search") or "Ingen").strip()
    return text if text in AI_CANDIDATE_SPECIAL_SEARCH_OPTIONS_V1864T else "Ingen"


def _ai_candidate_active_search_weights_v1864t(config: dict | None = None) -> dict[str, float]:
    config = config or {}
    special = _ai_candidate_special_search_v1864t(config)
    if special != "Ingen":
        return dict(AI_CANDIDATE_SPECIAL_SEARCH_WEIGHTS_V1864T.get(special, {}))
    active = _ai_candidate_core_signal_keys_v1864t(config.get("active_core_signals"))
    defaults = _ai_candidate_default_core_weights_v1864t(active)
    weights = {
        "momentum": float(config.get("search_momentum_weight", defaults.get("momentum", 0)) or 0),
        "estimate": float(config.get("search_estimate_weight", defaults.get("estimate", 0)) or 0),
        "insider": float(config.get("search_insider_weight", defaults.get("insider", 0)) or 0),
    }
    return {key: value for key, value in weights.items() if key in active and value > 0}


def _ai_candidate_search_label_v1864t(config: dict | None = None) -> str:
    special = _ai_candidate_special_search_v1864t(config)
    if special != "Ingen":
        return f"Spesialsøk: {special}"
    return " + ".join(_ai_candidate_core_signal_labels_v1864t((config or {}).get("active_core_signals"))) or "Kombinasjonssøk"


def _ai_candidate_search_weight_label_v1864t(config: dict | None = None) -> str:
    weights = _ai_candidate_active_search_weights_v1864t(config)
    labels = {
        "momentum": "Momentum",
        "estimate": "Estimat",
        "insider": "Eiertrykk",
        "growth": "Vekst",
        "technical": "Trend",
        "volume": "Volum",
        "result_shock": "Resultatsjokk",
        "sector_leader": "Sektorleder",
        "short_squeeze": "Short squeeze",
    }
    total = sum(max(0.0, float(value or 0.0)) for value in weights.values()) or 1.0
    return ", ".join(f"{labels.get(key, key)} {round((float(value) / total) * 100):.0f}%" for key, value in weights.items())


def _ai_candidate_source_support_mode_v1864u(config: dict | None = None) -> str:
    text = str((config or {}).get("source_support_mode") or "Vis som info").strip()
    return text if text in AI_CANDIDATE_SOURCE_SUPPORT_MODES_V1864U else "Vis som info"


def _ai_candidate_source_support_scoring_v1864u(config: dict | None = None) -> bool:
    return _ai_candidate_source_support_mode_v1864u(config) == "Bruk som støtte i score"


def _ai_candidate_market_climate_mode_v1865(config: dict | None = None) -> str:
    text = str((config or {}).get("market_climate_mode") or "Bruk i score").strip()
    return text if text in AI_CANDIDATE_MARKET_CLIMATE_MODES_V1865 else "Bruk i score"


def _ai_candidate_market_climate_snapshot_v1865(config: dict | None = None) -> dict | None:
    if _ai_candidate_market_climate_mode_v1865(config) == "Av":
        return None
    raw = (config or {}).get("_market_climate_snapshot")
    if isinstance(raw, dict):
        return raw
    try:
        loaded = load_latest_market_climate_snapshot()
        return loaded if isinstance(loaded, dict) else None
    except Exception:
        return None


def _ai_candidate_market_climate_summary_v1865(snapshot: dict | None) -> str:
    if not isinstance(snapshot, dict):
        return "Markedsklima mangler"
    score = snapshot.get("climate_score")
    confidence = snapshot.get("confidence")
    label = snapshot.get("label") or "-"
    created = snapshot.get("created_at") or "-"
    return f"{label} {score}/100, confidence {confidence}%, oppdatert {created}"


def _ai_candidate_market_climate_level_v1866(snapshot: dict | None = None, score: float | None = None) -> dict:
    raw = (snapshot or {}).get("climate_level") if isinstance(snapshot, dict) else None
    if isinstance(raw, dict) and raw:
        return dict(raw)
    try:
        number = float(score if score is not None else (snapshot or {}).get("climate_score"))
    except Exception:
        number = 50.0
    if number >= 75:
        return {"Nivå": "Risk-on / høyt", "Fargekode": "Grønn", "Farge": "#16a34a", "Scoreintervall": "75-100", "Tolkning": "Grønt klima: vekst og momentum kan få litt mer rom."}
    if number >= 60:
        return {"Nivå": "Støttende", "Fargekode": "Grønn", "Farge": "#22c55e", "Scoreintervall": "60-74", "Tolkning": "Støttende klima: normal kandidatjakt med god datakvalitet."}
    if number >= 45:
        return {"Nivå": "Nøytralt / blandet", "Fargekode": "Gul", "Farge": "#f59e0b", "Scoreintervall": "45-59", "Tolkning": "Blandet klima: aksjesignalene må bære caset."}
    if number >= 30:
        return {"Nivå": "Svakere / oransje", "Fargekode": "Oransje", "Farge": "#f97316", "Scoreintervall": "30-44", "Tolkning": "Oransje klima: motoren blir strengere."}
    return {"Nivå": "Risk-off / rødt", "Fargekode": "Rød", "Farge": "#dc2626", "Scoreintervall": "0-29", "Tolkning": "Rødt klima: bare svært sterke signaler bør slippe høyt opp."}


def _ai_candidate_market_climate_badge_v1866(climate_effect: dict | None) -> str:
    climate_effect = climate_effect if isinstance(climate_effect, dict) else {}
    code = str(climate_effect.get("level_code") or "-")
    level = str(climate_effect.get("level") or "-")
    symbol_map = {"Grønn": "-", "Gul": "-", "Oransje": "-", "Rød": "-"}
    return f"{symbol_map.get(code, '-')} {code}: {level}"


def _ai_candidate_market_climate_compact_v1865(config: dict | None = None) -> dict:
    snapshot = _ai_candidate_market_climate_snapshot_v1865(config)
    mode = _ai_candidate_market_climate_mode_v1865(config)
    if mode == "Av":
        return {"mode": mode, "available": False, "summary": "Markedsklima er av", "snapshot": None}
    if not isinstance(snapshot, dict):
        return {"mode": mode, "available": False, "summary": "Markedsklima mangler", "snapshot": None}
    factor_rows = [
        {
            "Faktor": row.get("Faktor"),
            "Score": row.get("Score"),
            "Status": row.get("Status"),
            "Målt verdi": row.get("Målt verdi"),
            "Lavt nivå": row.get("Lavt nivå"),
            "Normalt nivå": row.get("Normalt nivå"),
            "Høyt nivå": row.get("Høyt nivå"),
            "Nivå": row.get("Nivå") or row.get("Status"),
            "Bevis": row.get("Bevis"),
        }
        for row in (snapshot.get("factor_rows") or [])
        if isinstance(row, dict)
    ]
    climate_effect = _ai_candidate_market_climate_effect_v1865({**(config or {}), "_market_climate_snapshot": snapshot})
    return {
        "mode": mode,
        "available": True,
        "created_at": snapshot.get("created_at"),
        "label": snapshot.get("label"),
        "climate_score": snapshot.get("climate_score"),
        "confidence": snapshot.get("confidence"),
        "climate_level": _ai_candidate_market_climate_level_v1866(snapshot),
        "level_rows": snapshot.get("level_rows") or [],
        "score_ranges": snapshot.get("score_ranges") or [],
        "action": snapshot.get("action"),
        "summary": _ai_candidate_market_climate_summary_v1865(snapshot),
        "effect_text": climate_effect.get("effect_text"),
        "impact_text": climate_effect.get("impact_text"),
        "effect_delta": climate_effect.get("delta"),
        "effect_cap": climate_effect.get("cap"),
        "missing_factors": snapshot.get("missing_factors") or [],
        "factor_rows": factor_rows,
    }


def _ai_candidate_market_climate_effect_v1865(config: dict | None = None) -> dict:
    mode = _ai_candidate_market_climate_mode_v1865(config)
    snapshot = _ai_candidate_market_climate_snapshot_v1865(config)
    if mode == "Av":
        return {"mode": mode, "available": False, "delta": 0.0, "label": "Av", "summary": "Markedsklima er av", "flags": [], "missing": []}
    if not isinstance(snapshot, dict):
        missing = ["Markedsklima mangler"] if _ai_candidate_bool_v1864r(config or {}, "market_climate_warn_missing") else []
        return {"mode": mode, "available": False, "delta": 0.0, "label": "Mangler", "summary": "Markedsklima mangler", "flags": [], "missing": missing}
    try:
        climate_score = float(snapshot.get("climate_score") or 50.0)
    except Exception:
        climate_score = 50.0
    try:
        confidence = float(snapshot.get("confidence") or 50.0)
    except Exception:
        confidence = 50.0
    weight = max(0.0, min(2.0, _ai_candidate_num_v1864q(config or {}, "market_climate_score_weight")))
    confidence_factor = max(0.35, min(1.0, confidence / 100.0))
    delta = round((((climate_score - 50.0) / 50.0) * weight * confidence_factor) if mode == "Bruk i score" else 0.0, 2)
    level = _ai_candidate_market_climate_level_v1866(snapshot, climate_score)
    flags: list[str] = []
    if climate_score < 30:
        flags.append("Rødt markedsklima")
    elif climate_score < 45:
        flags.append("Oransje markedsklima")
    elif climate_score < _ai_candidate_num_v1864q(config or {}, "market_climate_cap_threshold"):
        flags.append("Svakt markedsklima")
    elif climate_score >= 70:
        flags.append("Markedsklima støtter risk-on")
    cap = None
    if (
        mode == "Bruk i score"
        and _ai_candidate_bool_v1864r(config or {}, "market_climate_cap_enabled")
        and climate_score < _ai_candidate_num_v1864q(config or {}, "market_climate_cap_threshold")
    ):
        cap = _ai_candidate_num_v1864q(config or {}, "market_climate_low_score_cap")
    factor_bits = []
    for row in (snapshot.get("factor_rows") or [])[:4]:
        if isinstance(row, dict):
            factor_bits.append(f"{row.get('Faktor')}: {row.get('Score')}/100 ({row.get('Status')})")
    effect_text = "Ingen scoreeffekt"
    if mode == "Bruk i score":
        effect_text = f"{delta:+.2f}"
        if cap is not None:
            effect_text += f" | cap {float(cap):.2f}"
    impact_text = str(level.get("Tolkning") or "")
    if mode == "Vis som info":
        impact_text = "Klima vises som forklaring, men påvirker ikke kandidat-score."
    elif mode == "Av":
        impact_text = "Klima er slått av for denne kjøringen."
    return {
        "mode": mode,
        "available": True,
        "delta": delta,
        "cap": cap,
        "score": round(climate_score, 1),
        "confidence": round(confidence, 1),
        "label": snapshot.get("label") or "-",
        "level": level.get("Nivå") or snapshot.get("label") or "-",
        "level_color": level.get("Farge") or "#64748b",
        "level_code": level.get("Fargekode") or "-",
        "range": level.get("Scoreintervall") or "-",
        "effect_text": effect_text,
        "impact_text": impact_text,
        "summary": _ai_candidate_market_climate_summary_v1865(snapshot),
        "evidence": "; ".join(factor_bits) or "-",
        "flags": flags,
        "missing": list(snapshot.get("missing_factors") or []),
    }


def _ai_candidate_runtime_config_with_climate_v1865(config: dict | None = None) -> dict:
    runtime = dict(config or {})
    snapshot = _ai_candidate_market_climate_snapshot_v1865(runtime)
    if isinstance(snapshot, dict):
        runtime["_market_climate_snapshot"] = snapshot
    return runtime


def _ai_candidate_source_list_v1864q(source_or_sources) -> list[str]:
    raw_items = source_or_sources if isinstance(source_or_sources, (list, tuple, set)) else [source_or_sources]
    out: list[str] = []
    for raw in raw_items or []:
        text = str(raw or "").strip()
        if not text:
            continue
        if text == "Kombiner kilder":
            for item in ["Marked", *AI_CANDIDATE_IMPORT_SOURCES_V1864Q]:
                if item not in out:
                    out.append(item)
            continue
        if text in AI_CANDIDATE_SOURCE_OPTIONS_V1864Q and text not in out:
            out.append(text)
    return out or ["Marked"]


def _ai_candidate_source_label_v1864q(sources) -> str:
    return " + ".join(_ai_candidate_source_list_v1864q(sources))


def _ai_candidate_horizon_v1864s(config: dict | None = None) -> str:
    text = str((config or {}).get("horizon") or "1-6 mnd").strip()
    return text if text in AI_CANDIDATE_HORIZON_OPTIONS_V1864S else "1-6 mnd"


def _ai_candidate_standard_config_v1864s(horizon: str | None = None) -> dict:
    selected = horizon if horizon in AI_CANDIDATE_HORIZON_OPTIONS_V1864S else "1-6 mnd"
    config = dict(AI_CANDIDATE_EVALUATION_DEFAULTS_V1864Q)
    config.update(AI_CANDIDATE_HORIZON_DEFAULTS_V1864S.get(selected, {}))
    config["horizon"] = selected
    config["profile_name"] = f"Standard {selected}"
    return config


def _ai_candidate_load_evaluation_config_v1864q() -> dict:
    settings = load_settings() or {}
    stored = settings.get(AI_CANDIDATE_EVALUATION_SETTINGS_KEY_V1864Q)
    stored_horizon = stored.get("horizon") if isinstance(stored, dict) else None
    config = _ai_candidate_standard_config_v1864s(stored_horizon)
    if isinstance(stored, dict):
        for key, value in stored.items():
            if key in config:
                config[key] = value
    config["horizon"] = _ai_candidate_horizon_v1864s(config)
    return config


def _ai_candidate_save_evaluation_config_v1864q(config: dict) -> None:
    settings = load_settings() or {}
    settings[AI_CANDIDATE_EVALUATION_SETTINGS_KEY_V1864Q] = dict(config)
    save_settings(settings)


def _ai_candidate_num_v1864q(config: dict, key: str) -> float:
    try:
        return float(config.get(key, AI_CANDIDATE_EVALUATION_DEFAULTS_V1864Q.get(key, 0.0)))
    except Exception:
        return float(AI_CANDIDATE_EVALUATION_DEFAULTS_V1864Q.get(key, 0.0))


def _ai_candidate_confidence_number_v1864q(value) -> float:
    if value in (None, ""):
        return 0.0
    try:
        return float(str(value).replace("%", "").strip())
    except Exception:
        return 0.0


def _ai_candidate_bool_v1864r(config: dict, key: str) -> bool:
    value = (config or {}).get(key, AI_CANDIDATE_EVALUATION_DEFAULTS_V1864Q.get(key, False))
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "ja", "yes", "on"}
    return bool(value)


def _ai_candidate_clamp_v1864r(value, low: float = 0.0, high: float = 10.0) -> float:
    try:
        number = float(value)
    except Exception:
        number = 5.0
    return max(float(low), min(float(high), number))


def _ai_candidate_scorepart_v1864r(item: dict, key: str, default: float = 5.0) -> float:
    parts = item.get("score_parts") if isinstance(item, dict) else {}
    value = (parts or {}).get(key) if isinstance(parts, dict) else None
    if value in (None, ""):
        value = item.get(key) if isinstance(item, dict) else None
    try:
        number = float(value)
    except Exception:
        return float(default)
    if 0.0 <= number <= 1.0:
        number *= 10.0
    elif 10.0 < number <= 100.0:
        number /= 10.0
    return _ai_candidate_clamp_v1864r(number)


def _ai_candidate_hist_snapshot_v1864r(item: dict) -> dict:
    hist = item.get("hist") if isinstance(item, dict) else None
    out = {
        "above_50dma": None,
        "above_200dma": None,
        "near_52w_high": None,
        "last_close": None,
        "ma50": None,
        "ma200": None,
        "high_52w": None,
        "pct_of_52w_high": None,
        "last_volume": None,
        "avg_volume_20": None,
        "avg_volume_50": None,
        "volume_ratio_20": None,
        "volume_ratio_50": None,
        "volume_boost": None,
        "last_price_days_old": None,
    }
    if hist is None or not isinstance(hist, pd.DataFrame) or hist.empty or "Close" not in hist:
        return out
    close = hist["Close"].dropna()
    if close.empty:
        return out
    last = float(close.iloc[-1])
    out["last_close"] = last
    if len(close) >= 50:
        ma50 = float(close.tail(50).mean())
        out["ma50"] = ma50
        out["above_50dma"] = bool(ma50 and last >= ma50)
    if len(close) >= 200:
        ma200 = float(close.tail(200).mean())
        out["ma200"] = ma200
        out["above_200dma"] = bool(ma200 and last >= ma200)
    if len(close) >= 120:
        high_52w = float(close.tail(min(252, len(close))).max())
        out["high_52w"] = high_52w
        out["pct_of_52w_high"] = (last / high_52w * 100.0) if high_52w else None
        out["near_52w_high"] = bool(high_52w and last >= high_52w * 0.90)
    if "Volume" in hist:
        volume = hist["Volume"].dropna()
        if not volume.empty:
            out["last_volume"] = float(volume.iloc[-1])
        if len(volume) >= 20:
            avg20 = float(volume.tail(20).mean())
            out["avg_volume_20"] = avg20
            out["volume_ratio_20"] = (float(volume.iloc[-1]) / avg20) if avg20 else None
        if len(volume) >= 50:
            avg50 = float(volume.tail(50).mean())
            out["avg_volume_50"] = avg50
            out["volume_ratio_50"] = (float(volume.iloc[-1]) / avg50) if avg50 else None
        if len(volume) >= 60:
            recent = float(volume.tail(20).mean())
            older = float(volume.tail(60).head(40).mean())
            out["volume_boost"] = (recent / older) if older else None
    try:
        latest = close.index[-1]
        if hasattr(latest, "date"):
            out["last_price_days_old"] = max(0, (datetime.now().date() - latest.date()).days)
    except Exception:
        pass
    return out


def _ai_candidate_metric_text_v1864u(value, decimals: int = 2, suffix: str = "") -> str:
    if value in (None, ""):
        return "-"
    try:
        number = float(value)
    except Exception:
        return str(value)
    return f"{number:,.{decimals}f}{suffix}"


def _ai_candidate_ratio_text_v1864u(value) -> str:
    if value in (None, ""):
        return "-"
    try:
        return f"{float(value):.2f}x"
    except Exception:
        return "-"


def _ai_candidate_bool_text_v1864u(value) -> str:
    if value is True:
        return "Ja"
    if value is False:
        return "Nei"
    return "Mangler"


def _ai_candidate_liquidity_status_v1864u(snapshot: dict, config: dict | None = None) -> str:
    avg20 = snapshot.get("avg_volume_20") if isinstance(snapshot, dict) else None
    if avg20 in (None, ""):
        return "Mangler volumdata"
    threshold = _ai_candidate_num_v1864q(config or {}, "min_avg_volume")
    try:
        return "OK" if float(avg20) >= float(threshold) else "Svak"
    except Exception:
        return "Mangler volumdata"


def _ai_candidate_technical_evidence_text_v1864u(snapshot: dict, config: dict | None = None) -> str:
    if not isinstance(snapshot, dict) or not snapshot:
        return "Teknisk bevis mangler"
    parts = [
        f"Kurs {_ai_candidate_metric_text_v1864u(snapshot.get('last_close'))}",
        f"52u høy {_ai_candidate_metric_text_v1864u(snapshot.get('high_52w'))}",
        f"{_ai_candidate_metric_text_v1864u(snapshot.get('pct_of_52w_high'), 1, '%')} av 52u",
        f"over MA50 {_ai_candidate_bool_text_v1864u(snapshot.get('above_50dma'))}",
        f"over MA200 {_ai_candidate_bool_text_v1864u(snapshot.get('above_200dma'))}",
        f"vol/20d {_ai_candidate_ratio_text_v1864u(snapshot.get('volume_ratio_20'))}",
        f"vol/50d {_ai_candidate_ratio_text_v1864u(snapshot.get('volume_ratio_50'))}",
        f"likviditet {_ai_candidate_liquidity_status_v1864u(snapshot, config)}",
    ]
    return " | ".join(parts)


AI_CANDIDATE_LIVE_SIGNAL_LIMIT_V1864X = 40


def _ai_candidate_finnhub_ready_v1864x() -> bool:
    try:
        from runtime_env import data_source_env_status

        return bool((data_source_env_status() or {}).get("finnhub_key"))
    except Exception:
        return False


def _ai_candidate_fmp_ready_v1864y() -> bool:
    try:
        from runtime_env import data_source_env_status

        return bool((data_source_env_status() or {}).get("fmp_key"))
    except Exception:
        return False


def _ai_candidate_live_signal_limit_v1864x(config: dict | None, row_count: int, result_limit: int | None = None) -> int:
    base = max(int(result_limit or 0), 12)
    special = _ai_candidate_special_search_v1864t(config)
    active = set(_ai_candidate_active_search_weights_v1864t(config).keys())
    if special in {"Resultatsjokk", "Vekstakselerasjon", "Katalysator-klynge"} or {"estimate", "insider"} & active:
        base = max(base, 30)
    return max(0, min(int(row_count or 0), AI_CANDIDATE_LIVE_SIGNAL_LIMIT_V1864X, base))


def _ai_candidate_safe_float_v1864x(value, default=None):
    try:
        if value in (None, ""):
            return default
        return float(value)
    except Exception:
        return default


def _ai_candidate_score_0_10_from_unit_v1864x(value):
    number = _ai_candidate_safe_float_v1864x(value, None)
    if number is None:
        return None
    if 0.0 <= number <= 1.0:
        number *= 10.0
    elif 10.0 < number <= 100.0:
        number /= 10.0
    return round(_ai_candidate_clamp_v1864r(number), 2)


def _ai_candidate_money_text_v1864x(value) -> str:
    number = _ai_candidate_safe_float_v1864x(value, None)
    if number is None:
        return "-"
    abs_number = abs(number)
    if abs_number >= 1_000_000_000:
        return f"{number / 1_000_000_000:.2f} mrd"
    if abs_number >= 1_000_000:
        return f"{number / 1_000_000:.2f} mill"
    if abs_number >= 1_000:
        return f"{number / 1_000:.1f}k"
    return f"{number:.2f}"


@st.cache_data(ttl=3600, show_spinner=False)
def _ai_candidate_fetch_live_signal_packet_v1864x(ticker: str, finnhub_ready: bool, fmp_ready: bool = False) -> dict:
    symbol = normalize_user_ticker(ticker)
    packet = {
        "ticker": symbol,
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "finnhub_ready": bool(finnhub_ready),
        "fmp_ready": bool(fmp_ready),
        "analyst": {},
        "earnings": {},
        "insider": {},
        "fmp": {},
    }
    if not symbol:
        packet["status"] = "Ticker mangler"
        return packet
    if not finnhub_ready and not fmp_ready:
        packet["status"] = "FINNHUB_API_KEY og FMP_API_KEY mangler"
        return packet
    if finnhub_ready:
        try:
            packet["analyst"] = dict(get_analyst_trend(symbol) or {})
        except Exception as exc:
            packet["analyst"] = {"error": str(exc)}
        try:
            packet["earnings"] = dict(get_earnings(symbol) or {})
        except Exception as exc:
            packet["earnings"] = {"error": str(exc)}
        try:
            packet["insider"] = dict(get_insider_data(symbol) or {})
        except Exception as exc:
            packet["insider"] = {"error": str(exc)}
    if fmp_ready:
        try:
            packet["fmp"] = dict(fetch_fmp_signal_packet(symbol) or {})
        except Exception as exc:
            packet["fmp"] = {"error": str(exc), "status": "FMP-feil"}
    providers = []
    if finnhub_ready:
        providers.append("Finnhub")
    if fmp_ready:
        providers.append("FMP")
    packet["status"] = "Hentet: " + " + ".join(providers)
    return packet


def _ai_candidate_analyst_detail_v1864x(analyst: dict) -> tuple[str, float | None, str]:
    if not isinstance(analyst, dict) or not analyst:
        return "Ingen analytikerdata hentet", None, "Mangler"
    error = str(analyst.get("error") or "").strip()
    counts = {
        "strongBuy": int(analyst.get("strongBuy") or 0),
        "buy": int(analyst.get("buy") or 0),
        "hold": int(analyst.get("hold") or 0),
        "sell": int(analyst.get("sell") or 0),
        "strongSell": int(analyst.get("strongSell") or 0),
    }
    total = sum(counts.values())
    if error:
        return f"Analytikerdata mangler: {error}", None, "Mangler"
    if total <= 0:
        return "Ingen analytikerkonsensus funnet", None, "Ingen treff"
    score = _ai_candidate_score_0_10_from_unit_v1864x(analyst.get("score"))
    detail = (
        f"Anbefalinger: strong buy {counts['strongBuy']}, buy {counts['buy']}, hold {counts['hold']}, "
        f"sell {counts['sell']}, strong sell {counts['strongSell']} | trend {analyst.get('trend') or '-'}"
    )
    if analyst.get("period"):
        detail += f" | periode {analyst.get('period')}"
    return detail, score, "Konsensus funnet"


def _ai_candidate_earnings_detail_v1864x(earnings: dict) -> tuple[str, str]:
    if not isinstance(earnings, dict) or not earnings:
        return "Ingen resultatkalender hentet", "Mangler"
    error = str(earnings.get("error") or "").strip()
    if error:
        return f"Resultatkalender mangler: {error}", "Mangler"
    date_text = str(earnings.get("date") or "").strip()
    eps_estimate = earnings.get("epsEstimate")
    revenue_estimate = earnings.get("revenueEstimate")
    if not date_text and eps_estimate in (None, "") and revenue_estimate in (None, ""):
        return "Ingen nær resultatdato/estimat funnet", "Ingen treff"
    bits = []
    if date_text:
        bits.append(f"dato {date_text}")
    if earnings.get("days_until") not in (None, ""):
        bits.append(f"{earnings.get('days_until')} dager til")
    if eps_estimate not in (None, ""):
        bits.append(f"EPS-estimat {eps_estimate}")
    if revenue_estimate not in (None, ""):
        bits.append(f"omsetningsestimat {_ai_candidate_money_text_v1864x(revenue_estimate)}")
    return " | ".join(bits) or "Resultatkalender funnet", "Kalender/estimat funnet"


def _ai_candidate_insider_detail_v1864x(insider: dict) -> tuple[str, float | None, str, str | None]:
    if not isinstance(insider, dict) or not insider:
        return "Ingen insiderdata hentet", None, "Mangler", None
    error = str(insider.get("error") or "").strip()
    if error:
        return f"Insiderdata mangler: {error}", None, "Mangler", None
    score = _ai_candidate_score_0_10_from_unit_v1864x(insider.get("score"))
    buy_count = int(insider.get("buy_count") or 0)
    sell_count = int(insider.get("sell_count") or 0)
    transactions = int(insider.get("transactions") or 0)
    latest_type = str(insider.get("latest_type") or "").strip()
    latest_date = insider.get("latest_date")
    latest_value = None
    latest_rows = insider.get("latest_transactions") if isinstance(insider.get("latest_transactions"), list) else []
    if latest_rows and isinstance(latest_rows[0], dict):
        latest_value = latest_rows[0].get("value")
    if transactions <= 0 and buy_count <= 0 and sell_count <= 0:
        return "Ingen insidertransaksjoner i valgt periode", score, "Ingen treff", None
    detail = (
        f"{insider.get('label') or 'Insiderbilde'} | kjøp {buy_count}, salg {sell_count}, "
        f"transaksjoner {transactions}, siste {latest_type or '-'} {latest_date or '-'}"
    )
    if latest_value not in (None, ""):
        detail += f", siste verdi {_ai_candidate_money_text_v1864x(latest_value)}"
    return detail, score, "Transaksjoner funnet", latest_value


def _ai_candidate_merge_signal_score_v1864y(existing, fresh, fresh_weight: float = 0.60) -> float | None:
    fresh_score = _ai_candidate_score_0_10_from_unit_v1864x(fresh)
    if fresh_score is None:
        return _ai_candidate_score_0_10_from_unit_v1864x(existing)
    existing_score = _ai_candidate_score_0_10_from_unit_v1864x(existing)
    if existing_score is None:
        return fresh_score
    weight = max(0.0, min(1.0, float(fresh_weight or 0.60)))
    return round(_ai_candidate_clamp_v1864r(existing_score * (1.0 - weight) + fresh_score * weight), 2)


def _ai_candidate_fmp_analyst_detail_v1864y(analyst: dict) -> tuple[str, float | None, str]:
    if not isinstance(analyst, dict) or not analyst:
        return "Ingen FMP analytikerdata hentet", None, "Mangler"
    error = str(analyst.get("error") or "").strip()
    if error:
        return f"FMP analytikerdata mangler: {error}", None, "Mangler"
    score = _ai_candidate_score_0_10_from_unit_v1864x(analyst.get("score"))
    detail = str(analyst.get("detail") or "").strip() or "FMP analytiker-/estimatdata funnet"
    if score is None:
        return detail, None, "Ingen treff"
    return detail, score, "FMP estimat/analytiker funnet"


def _ai_candidate_fmp_earnings_detail_v1864y(earnings: dict) -> tuple[str, str]:
    if not isinstance(earnings, dict) or not earnings:
        return "Ingen FMP earnings hentet", "Mangler"
    error = str(earnings.get("error") or "").strip()
    if error:
        return f"FMP earnings mangler: {error}", "Mangler"
    detail = str(earnings.get("detail") or "").strip()
    if not detail and not earnings.get("date") and earnings.get("epsEstimate") in (None, ""):
        return "Ingen FMP earnings-treff", "Ingen treff"
    return detail or "FMP earnings funnet", "FMP earnings funnet"


def _ai_candidate_fmp_insider_detail_v1864y(insider: dict) -> tuple[str, float | None, str, str | None]:
    if not isinstance(insider, dict) or not insider:
        return "Ingen FMP insiderdata hentet", None, "Mangler", None
    error = str(insider.get("error") or "").strip()
    if error:
        return f"FMP insiderdata mangler: {error}", None, "Mangler", None
    score = _ai_candidate_score_0_10_from_unit_v1864x(insider.get("score"))
    transactions = int(insider.get("transactions") or 0)
    if transactions <= 0:
        return str(insider.get("label") or "Ingen FMP insiderhandler"), score, "Ingen treff", None
    latest_value = None
    latest_rows = insider.get("latest_transactions") if isinstance(insider.get("latest_transactions"), list) else []
    if latest_rows and isinstance(latest_rows[0], dict):
        latest_value = latest_rows[0].get("value")
    detail = str(insider.get("detail") or "").strip() or (
        f"{insider.get('label') or 'FMP insiderbilde'} | kjop {int(insider.get('buy_count') or 0)}, "
        f"salg {int(insider.get('sell_count') or 0)}, transaksjoner {transactions}"
    )
    return detail, score, "FMP transaksjoner funnet", latest_value


def _ai_candidate_apply_live_signal_packet_v1864x(item: dict, packet: dict, *, enriched: bool) -> dict:
    row = dict(item or {})
    sources: list[str] = []
    statuses: list[str] = []
    if not enriched:
        row["live_signal_status"] = "Ikke hentet; utenfor fersk-signalgrense"
        return row
    finnhub_ready = bool((packet or {}).get("finnhub_ready"))
    fmp_ready = bool((packet or {}).get("fmp_ready"))
    if not finnhub_ready and not fmp_ready:
        row["live_signal_status"] = "FINNHUB_API_KEY og FMP_API_KEY mangler"
        row["estimate_signal_status"] = "Mangler"
        row["insider_signal_status"] = "Mangler"
        row["earnings_signal_status"] = "Mangler"
        return row

    analyst_detail, analyst_score, analyst_status = _ai_candidate_analyst_detail_v1864x((packet or {}).get("analyst") or {})
    row["estimate_signal_detail"] = analyst_detail
    row["estimate_signal_status"] = analyst_status
    if analyst_score is not None:
        row["analyst_score"] = analyst_score
        row["analyst_revision_score"] = analyst_score
        row["estimate_revision_score"] = analyst_score
        sources.append("Finnhub analytikerkonsensus")
    statuses.append(f"Estimat: {analyst_status}")

    earnings_detail, earnings_status = _ai_candidate_earnings_detail_v1864x((packet or {}).get("earnings") or {})
    earnings = (packet or {}).get("earnings") or {}
    row["earnings_signal_detail"] = earnings_detail
    row["earnings_signal_status"] = earnings_status
    if earnings.get("date"):
        row["earnings_date"] = earnings.get("date")
        row["latest_earnings_date"] = earnings.get("date")
    if earnings.get("epsEstimate") not in (None, ""):
        row["eps_estimate"] = earnings.get("epsEstimate")
    if earnings.get("revenueEstimate") not in (None, ""):
        row["revenue_estimate"] = earnings.get("revenueEstimate")
    if earnings_status == "Kalender/estimat funnet":
        sources.append("Finnhub resultatkalender")
    statuses.append(f"Resultat: {earnings_status}")

    insider_detail, insider_score, insider_status, latest_value = _ai_candidate_insider_detail_v1864x((packet or {}).get("insider") or {})
    insider = (packet or {}).get("insider") or {}
    row["insider_signal_detail"] = insider_detail
    row["insider_signal_status"] = insider_status
    if insider_score is not None:
        row["insider_score"] = round(insider_score / 10.0, 3)
        row["insider_label"] = insider.get("label") or row.get("insider_label") or "Insiderdata"
        row["insider_transactions"] = insider.get("transactions", row.get("insider_transactions"))
        row["insider_latest_type"] = insider.get("latest_type", row.get("insider_latest_type"))
        row["insider_latest_date"] = insider.get("latest_date", row.get("insider_latest_date"))
        row["insider_buy_count"] = insider.get("buy_count")
        row["insider_sell_count"] = insider.get("sell_count")
        row["insider_buy_shares"] = insider.get("buy_shares")
        row["insider_sell_shares"] = insider.get("sell_shares")
        if latest_value not in (None, ""):
            row["insider_latest_value"] = latest_value
        sources.append("Finnhub insider")
    statuses.append(f"Insider: {insider_status}")

    fmp = (packet or {}).get("fmp") if isinstance((packet or {}).get("fmp"), dict) else {}
    if fmp_ready:
        fmp_analyst_detail, fmp_analyst_score, fmp_analyst_status = _ai_candidate_fmp_analyst_detail_v1864y((fmp or {}).get("analyst") or {})
        if fmp_analyst_detail:
            existing_detail = str(row.get("estimate_signal_detail") or "").strip()
            keep_existing = existing_detail and "mangler" not in existing_detail.lower() and not existing_detail.lower().startswith("ingen ")
            row["estimate_signal_detail"] = " | ".join(
                part for part in [existing_detail if keep_existing else "", f"FMP: {fmp_analyst_detail}"] if part
            ) or f"FMP: {fmp_analyst_detail}"
        if fmp_analyst_score is not None:
            merged_estimate_score = _ai_candidate_merge_signal_score_v1864y(row.get("estimate_revision_score"), fmp_analyst_score, 0.65)
            row["analyst_score"] = merged_estimate_score
            row["analyst_revision_score"] = merged_estimate_score
            row["estimate_revision_score"] = merged_estimate_score
            row["estimate_signal_status"] = "FMP estimat/analytiker funnet"
            sources.append("FMP analyst/estimates")
        statuses.append(f"FMP estimat: {fmp_analyst_status}")

        fmp_earnings_detail, fmp_earnings_status = _ai_candidate_fmp_earnings_detail_v1864y((fmp or {}).get("earnings") or {})
        if fmp_earnings_detail:
            existing_earnings = str(row.get("earnings_signal_detail") or "").strip()
            keep_existing = existing_earnings and "mangler" not in existing_earnings.lower() and not existing_earnings.lower().startswith("ingen ")
            row["earnings_signal_detail"] = " | ".join(
                part for part in [existing_earnings if keep_existing else "", f"FMP: {fmp_earnings_detail}"] if part
            ) or f"FMP: {fmp_earnings_detail}"
        fmp_earnings = (fmp or {}).get("earnings") or {}
        if isinstance(fmp_earnings, dict) and not fmp_earnings.get("error"):
            if fmp_earnings.get("date"):
                row["earnings_date"] = fmp_earnings.get("date")
                row["latest_earnings_date"] = fmp_earnings.get("date")
            if fmp_earnings.get("epsEstimate") not in (None, ""):
                row["eps_estimate"] = fmp_earnings.get("epsEstimate")
            if fmp_earnings.get("epsActual") not in (None, ""):
                row["eps_actual"] = fmp_earnings.get("epsActual")
            if fmp_earnings.get("epsSurprisePct") not in (None, ""):
                row["eps_surprise_pct"] = fmp_earnings.get("epsSurprisePct")
                row["earnings_surprise_pct"] = fmp_earnings.get("epsSurprisePct")
            if fmp_earnings_status == "FMP earnings funnet":
                row["earnings_signal_status"] = "FMP earnings funnet"
                sources.append("FMP earnings")
        statuses.append(f"FMP earnings: {fmp_earnings_status}")

        fmp_insider_detail, fmp_insider_score, fmp_insider_status, fmp_latest_value = _ai_candidate_fmp_insider_detail_v1864y((fmp or {}).get("insider") or {})
        if fmp_insider_detail:
            existing_insider = str(row.get("insider_signal_detail") or "").strip()
            keep_existing = existing_insider and "mangler" not in existing_insider.lower() and not existing_insider.lower().startswith("ingen ")
            row["insider_signal_detail"] = " | ".join(
                part for part in [existing_insider if keep_existing else "", f"FMP: {fmp_insider_detail}"] if part
            ) or f"FMP: {fmp_insider_detail}"
        fmp_insider = (fmp or {}).get("insider") or {}
        if fmp_insider_score is not None:
            merged_insider_score = _ai_candidate_merge_signal_score_v1864y(row.get("insider_score"), fmp_insider_score, 0.65)
            row["insider_score"] = round(merged_insider_score / 10.0, 3) if merged_insider_score is not None else row.get("insider_score")
            row["insider_label"] = fmp_insider.get("label") or row.get("insider_label") or "FMP insiderdata"
            row["insider_transactions"] = fmp_insider.get("transactions", row.get("insider_transactions"))
            row["insider_latest_type"] = fmp_insider.get("latest_type", row.get("insider_latest_type"))
            row["insider_latest_date"] = fmp_insider.get("latest_date", row.get("insider_latest_date"))
            row["insider_buy_count"] = fmp_insider.get("buy_count", row.get("insider_buy_count"))
            row["insider_sell_count"] = fmp_insider.get("sell_count", row.get("insider_sell_count"))
            row["insider_buy_shares"] = fmp_insider.get("buy_shares", row.get("insider_buy_shares"))
            row["insider_sell_shares"] = fmp_insider.get("sell_shares", row.get("insider_sell_shares"))
            if fmp_latest_value not in (None, ""):
                row["insider_latest_value"] = fmp_latest_value
            row["insider_signal_status"] = "FMP transaksjoner funnet"
            sources.append("FMP insider")
        statuses.append(f"FMP insider: {fmp_insider_status}")

    row["live_signal_sources"] = ", ".join(dict.fromkeys(sources)) if sources else "Ingen ferske signaltreff"
    row["live_signal_status"] = " | ".join(statuses)
    row["live_signal_fetched_at"] = (packet or {}).get("fetched_at")
    return row


def _ai_candidate_enrich_live_signals_v1864x(
    ranked_rows: list[dict],
    config: dict | None,
    *,
    result_limit: int | None = None,
) -> tuple[list[dict], dict]:
    rows = [dict(row or {}) for row in (ranked_rows or []) if isinstance(row, dict)]
    finnhub_ready = _ai_candidate_finnhub_ready_v1864x()
    fmp_ready = _ai_candidate_fmp_ready_v1864y()
    enrich_limit = _ai_candidate_live_signal_limit_v1864x(config, len(rows), result_limit)
    enriched_rows: list[dict] = []
    fetched = 0
    matched_sources = 0
    for idx, row in enumerate(rows):
        ticker = normalize_user_ticker(row.get("ticker") or row.get("symbol"))
        should_enrich = bool(ticker and idx < enrich_limit)
        packet = _ai_candidate_fetch_live_signal_packet_v1864x(ticker, finnhub_ready, fmp_ready) if should_enrich else {}
        enriched = _ai_candidate_apply_live_signal_packet_v1864x(row, packet, enriched=should_enrich)
        fetched += 1 if should_enrich and (finnhub_ready or fmp_ready) else 0
        matched_sources += 1 if str(enriched.get("live_signal_sources") or "").strip() not in {"", "Ingen ferske signaltreff"} else 0
        enriched_rows.append(enriched)
    providers = []
    if finnhub_ready:
        providers.append("Finnhub")
    if fmp_ready:
        providers.append("FMP")
    status = " + ".join(providers) + " aktiv" if providers else "FINNHUB_API_KEY og FMP_API_KEY mangler"
    summary = {
        "provider": "Finnhub + FMP live-signaler",
        "enabled": bool(finnhub_ready or fmp_ready),
        "finnhub_enabled": bool(finnhub_ready),
        "fmp_enabled": bool(fmp_ready),
        "enrich_limit": enrich_limit,
        "fetched": fetched,
        "rows": len(rows),
        "rows_with_signal_source": matched_sources,
        "status": status,
    }
    return enriched_rows, summary


def _ai_candidate_estimate_evidence_text_v1864x(item: dict, signals: dict | None = None) -> str:
    detail = str((item or {}).get("estimate_signal_detail") or "").strip()
    earnings_detail = str((item or {}).get("earnings_signal_detail") or "").strip()
    bits = [detail] if detail else []
    if earnings_detail:
        bits.append(f"Resultatkalender: {earnings_detail}")
    if not bits:
        value = (signals or {}).get("estimate_revisions") if isinstance(signals, dict) else None
        bits.append(f"Estimatløftscore {value if value not in (None, '') else '-'}")
    return " | ".join(bits)


def _ai_candidate_insider_evidence_text_v1864x(item: dict) -> str:
    detail = str((item or {}).get("insider_signal_detail") or "").strip()
    if detail:
        return detail
    latest_type = _ai_candidate_first_value_v1864w(item, "insider_latest_type", "latest_insider_type")
    latest_date = _ai_candidate_first_value_v1864w(item, "insider_latest_date", "latest_insider_date")
    latest_value = _ai_candidate_first_value_v1864w(item, "insider_latest_value", "insider_value", "insider_amount")
    if latest_type or latest_date or latest_value:
        return f"Siste {latest_type or 'transaksjon'} {latest_date or ''} verdi {_ai_candidate_money_text_v1864x(latest_value)}".strip()
    return "Ingen konkrete innside-/eiertransaksjoner funnet"


def _ai_candidate_signal_scores_v1864r(item: dict, config: dict | None = None) -> dict:
    horizon = _ai_candidate_horizon_v1864s(config)
    snapshot = _ai_candidate_hist_snapshot_v1864r(item)
    ret_6m = _ai_candidate_clamp_v1864r(5.0 + float(item.get("ret_6m") or 0.0) * 8.0, 0.0, 10.0)
    ret_3m = _ai_candidate_clamp_v1864r(5.0 + float(item.get("ret_3m") or 0.0) * 10.0, 0.0, 10.0)
    ret_1m = _ai_candidate_clamp_v1864r(5.0 + float(item.get("ret_1m") or 0.0) * 8.0, 0.0, 10.0)
    momentum_part = _ai_candidate_scorepart_v1864r(item, "momentum", 5.0)
    if horizon == "1-3 mnd":
        relative_strength = momentum_part * 0.30 + ret_3m * 0.35 + ret_1m * 0.25 + ret_6m * 0.10
    elif horizon == "3-12 mnd":
        relative_strength = momentum_part * 0.35 + ret_6m * 0.45 + ret_3m * 0.15 + ret_1m * 0.05
    else:
        relative_strength = momentum_part * 0.45 + ret_6m * 0.30 + ret_3m * 0.20 + ret_1m * 0.05
    if snapshot.get("near_52w_high") is True:
        relative_strength += 0.35
    if snapshot.get("above_200dma") is False:
        relative_strength -= 0.90
    volume_boost = snapshot.get("volume_boost")
    try:
        if horizon == "1-3 mnd" and volume_boost is not None and float(volume_boost) >= 1.25:
            relative_strength += 0.30
        elif horizon == "3-12 mnd" and volume_boost is not None and float(volume_boost) < 0.80:
            relative_strength -= 0.20
    except Exception:
        pass
    volume_score = 5.0
    try:
        if volume_boost is not None:
            volume_score = 5.0 + (float(volume_boost) - 1.0) * 4.0
    except Exception:
        volume_score = 5.0
    if snapshot.get("above_50dma") is True:
        volume_score += 0.30
    if snapshot.get("above_200dma") is True:
        volume_score += 0.20

    estimate_score = None
    for key in ("estimate_revision_score", "eps_revision_score", "analyst_revision_score", "analyst_score"):
        if item.get(key) not in (None, ""):
            estimate_score = _ai_candidate_scorepart_v1864r(item, key, 5.0)
            break
    estimate_status = str(item.get("estimate_signal_status") or "").lower()
    estimate_missing = estimate_score is None or "mangler" in estimate_status
    if estimate_score is None:
        estimate_score = 5.0

    insider_status = str(item.get("insider_signal_status") or "").lower()
    insider_error = str(item.get("insider_error") or "").lower()
    insider_missing = (
        item.get("insider_score") in (None, "")
        or "mangler" in insider_status
        or "finnhub_api_key" in insider_error
        or "mangler finnhub" in insider_error
    )
    insider_score = None
    for key in ("insider_score", "insider_buy_score", "insider"):
        if item.get(key) not in (None, ""):
            insider_score = _ai_candidate_score_0_10_from_unit_v1864x(item.get(key))
            break
    if insider_score is None:
        insider_score = _ai_candidate_scorepart_v1864r(item, "insider", 5.0)
    latest_type = str(item.get("insider_latest_type") or "").upper()
    if latest_type == "BUY":
        insider_score += 0.60
    elif latest_type == "SELL":
        insider_score -= 0.55

    growth_missing = item.get("revenue_growth") in (None, "") and not (isinstance(item.get("score_parts"), dict) and "fundamental_growth" in item.get("score_parts"))
    growth_score = _ai_candidate_scorepart_v1864r(item, "fundamental_growth", 5.0)
    technical_score = _ai_candidate_scorepart_v1864r(item, "trend", 5.0)
    if snapshot.get("above_50dma") is True:
        technical_score += 0.60 if horizon == "1-3 mnd" else 0.40
    elif snapshot.get("above_50dma") is False:
        technical_score -= 0.75 if horizon == "1-3 mnd" else 0.55
    if snapshot.get("above_200dma") is True:
        technical_score += 0.70 if horizon == "3-12 mnd" else 0.50
    elif snapshot.get("above_200dma") is False:
        technical_score -= 1.35 if horizon == "3-12 mnd" else 1.20
    result_shock = estimate_score * 0.50 + growth_score * 0.25 + ret_1m * 0.25
    sector_leader = relative_strength * 0.70 + technical_score * 0.20 + volume_score * 0.10
    short_score = None
    for key in ("short_squeeze_score", "short_interest_score", "days_to_cover_score", "short_score"):
        if item.get(key) not in (None, ""):
            short_score = _ai_candidate_scorepart_v1864r(item, key, 5.0)
            break
    short_missing = short_score is None
    if short_score is None:
        short_score = 5.0
    if volume_score >= 7.0:
        short_score += 0.40
    if relative_strength >= 7.0:
        short_score += 0.30

    return {
        "relative_strength": round(_ai_candidate_clamp_v1864r(relative_strength), 2),
        "estimate_revisions": round(_ai_candidate_clamp_v1864r(estimate_score), 2),
        "insider_buying": round(_ai_candidate_clamp_v1864r(insider_score), 2),
        "growth": round(_ai_candidate_clamp_v1864r(growth_score), 2),
        "technical_trend": round(_ai_candidate_clamp_v1864r(technical_score), 2),
        "volume_breakout": round(_ai_candidate_clamp_v1864r(volume_score), 2),
        "result_shock": round(_ai_candidate_clamp_v1864r(result_shock), 2),
        "sector_leader": round(_ai_candidate_clamp_v1864r(sector_leader), 2),
        "short_squeeze": round(_ai_candidate_clamp_v1864r(short_score), 2),
        "estimate_missing": estimate_missing,
        "insider_missing": insider_missing,
        "growth_missing": growth_missing,
        "short_missing": short_missing,
        "snapshot": snapshot,
    }


def _ai_candidate_weighted_signal_score_v1864r(signals: dict, config: dict) -> float:
    family_scores = _ai_candidate_signal_family_scores_v1864t(signals)
    search_weights = _ai_candidate_active_search_weights_v1864t(config)
    if search_weights:
        total = sum(max(0.0, float(value or 0.0)) for value in search_weights.values())
        if total > 0:
            score = 0.0
            for family_key, weight in search_weights.items():
                score += float(family_scores.get(family_key, 5.0) or 0.0) * max(0.0, float(weight or 0.0))
            return round(_ai_candidate_clamp_v1864r(score / total), 2)
    weight_map = [
        ("relative_strength", "relative_strength_weight"),
        ("estimate_revisions", "estimate_revision_weight"),
        ("insider_buying", "insider_buy_weight"),
        ("growth", "growth_weight"),
        ("technical_trend", "technical_trend_weight"),
    ]
    total_weight = sum(max(0.0, _ai_candidate_num_v1864q(config, key)) for _, key in weight_map)
    if total_weight <= 0:
        total_weight = 100.0
    score = 0.0
    for signal_key, weight_key in weight_map:
        score += float(signals.get(signal_key) or 0.0) * max(0.0, _ai_candidate_num_v1864q(config, weight_key))
    return round(_ai_candidate_clamp_v1864r(score / total_weight), 2)


def _ai_candidate_signal_family_scores_v1864t(signals: dict) -> dict[str, float]:
    relative_strength = float(signals.get("relative_strength") or 5.0)
    estimate = float(signals.get("estimate_revisions") or 5.0)
    insider = float(signals.get("insider_buying") or 5.0)
    growth = float(signals.get("growth") or 5.0)
    technical = float(signals.get("technical_trend") or 5.0)
    volume = float(signals.get("volume_breakout") or 5.0)
    result_shock = float(signals.get("result_shock") or 5.0)
    sector_leader = float(signals.get("sector_leader") or 5.0)
    short_squeeze = float(signals.get("short_squeeze") or 5.0)
    catalyst_cluster = min(
        10.0,
        relative_strength * 0.30 + estimate * 0.25 + insider * 0.20 + growth * 0.15 + volume * 0.10,
    )
    return {
        "momentum": round(_ai_candidate_clamp_v1864r(relative_strength * 0.70 + technical * 0.20 + volume * 0.10), 2),
        "estimate": round(_ai_candidate_clamp_v1864r(estimate), 2),
        "insider": round(_ai_candidate_clamp_v1864r(insider), 2),
        "growth": round(_ai_candidate_clamp_v1864r(growth), 2),
        "technical": round(_ai_candidate_clamp_v1864r(technical), 2),
        "volume": round(_ai_candidate_clamp_v1864r(volume), 2),
        "result_shock": round(_ai_candidate_clamp_v1864r(result_shock), 2),
        "sector_leader": round(_ai_candidate_clamp_v1864r(sector_leader), 2),
        "short_squeeze": round(_ai_candidate_clamp_v1864r(short_squeeze), 2),
        "catalyst_cluster": round(_ai_candidate_clamp_v1864r(catalyst_cluster), 2),
    }


def _ai_candidate_parse_date_v1864s(value):
    text = str(value or "").strip()
    if not text:
        return None
    iso_match = re.search(r"(20\d{2})[-_]?([01]\d)[-_]?([0-3]\d)", text)
    if iso_match:
        try:
            return datetime(int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3))).date()
        except Exception:
            pass
    no_match = re.search(r"([0-3]?\d)[.\/-]([01]?\d)[.\/-](20\d{2})", text)
    if no_match:
        try:
            return datetime(int(no_match.group(3)), int(no_match.group(2)), int(no_match.group(1))).date()
        except Exception:
            pass
    for candidate in (text[:10], text):
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d", "%d.%m.%Y", "%d/%m/%Y"):
            try:
                return datetime.strptime(candidate, fmt).date()
            except Exception:
                continue
    year_match = re.search(r"\b(20\d{2})\b", text)
    if year_match:
        try:
            return datetime(int(year_match.group(1)), 12, 31).date()
        except Exception:
            return None
    return None


def _ai_candidate_days_old_v1864s(value) -> int | None:
    parsed = _ai_candidate_parse_date_v1864s(value)
    if parsed is None:
        return None
    return max(0, (datetime.now().date() - parsed).days)


def _ai_candidate_source_meta_v1864s() -> dict[str, dict]:
    meta = {
        "Finansavisen": {"data_date": "", "updated_at": "", "tickers": 0, "rows": 0},
        "Oljefond/NBIM": {"data_date": "", "updated_at": "", "tickers": 0, "rows": 0},
        "Folketrygdfondet": {"data_date": "", "updated_at": "", "tickers": 0, "rows": 0},
    }
    try:
        from finansavisen_bjellesau import finansavisen_status

        status = finansavisen_status() or {}
        meta["Finansavisen"].update({
            "data_date": status.get("last_date") or "",
            "updated_at": status.get("updated_at") or "",
            "tickers": int(status.get("overlay_tickers") or 0),
            "rows": int(status.get("rows") or 0),
        })
    except Exception:
        pass
    try:
        from nbim_radar import NBIM_OVERLAY_SETTINGS_KEY
        from folketrygdfondet import FOLKETRYGDFONDET_OVERLAY_SETTINGS_KEY

        settings = load_settings() or {}
        raw = settings.get(NBIM_OVERLAY_SETTINGS_KEY) if isinstance(settings, dict) else {}
        if isinstance(raw, dict):
            overlay = raw.get("overlay") if isinstance(raw.get("overlay"), dict) else {}
            source_file = str(raw.get("source_file") or raw.get("filename") or "")
            meta["Oljefond/NBIM"].update({
                "data_date": raw.get("source_as_of") or raw.get("as_of_date") or _ai_candidate_parse_date_v1864s(source_file) or "",
                "updated_at": raw.get("updated_at") or "",
                "tickers": len(overlay or {}),
                "rows": int(raw.get("rows_count") or len(raw.get("rows") or []) or 0),
            })
        raw = settings.get(FOLKETRYGDFONDET_OVERLAY_SETTINGS_KEY) if isinstance(settings, dict) else {}
        if isinstance(raw, dict):
            overlay = raw.get("overlay") if isinstance(raw.get("overlay"), dict) else {}
            rows = raw.get("rows") if isinstance(raw.get("rows"), list) else []
            source_file = str(raw.get("source_file") or raw.get("filename") or "")
            meta["Folketrygdfondet"].update({
                "data_date": raw.get("source_as_of") or raw.get("as_of_date") or _ai_candidate_parse_date_v1864s(source_file) or "",
                "updated_at": raw.get("updated_at") or "",
                "tickers": len(overlay or {}),
                "rows": len(rows or []),
            })
    except Exception:
        pass
    return meta


def _ai_candidate_source_freshness_v1864s(source_name: str, data_date, config: dict) -> dict:
    days_old = _ai_candidate_days_old_v1864s(data_date)
    full_days = _ai_candidate_num_v1864q(config, "source_full_bonus_days")
    partial_days = max(full_days, _ai_candidate_num_v1864q(config, "source_partial_bonus_days"))
    partial_factor = max(0.0, min(1.0, _ai_candidate_num_v1864q(config, "source_partial_bonus_factor")))
    if days_old is None:
        return {
            "source": source_name,
            "data_date": str(data_date or ""),
            "days_old": "",
            "status": "kildedato mangler",
            "bonus_factor": 0.0,
            "counts_for_multi": False,
            "flag": f"{source_name}: kildedato mangler",
        }
    if days_old <= full_days:
        return {
            "source": source_name,
            "data_date": str(data_date),
            "days_old": days_old,
            "status": "fersk",
            "bonus_factor": 1.0,
            "counts_for_multi": True,
            "flag": "",
        }
    if days_old <= partial_days:
        return {
            "source": source_name,
            "data_date": str(data_date),
            "days_old": days_old,
            "status": "eldre, redusert bonus",
            "bonus_factor": partial_factor,
            "counts_for_multi": not _ai_candidate_bool_v1864r(config, "exclude_old_sources_from_multi_bonus"),
            "flag": f"{source_name}: eldre kilde ({days_old} dager)",
        }
    return {
        "source": source_name,
        "data_date": str(data_date),
        "days_old": days_old,
        "status": "historisk støtte",
        "bonus_factor": 0.0,
        "counts_for_multi": False,
        "flag": f"{source_name}: gammel kilde ({days_old} dager)",
    }


def _ai_candidate_evidence_freshness_v1864s(
    evidence: list[str],
    overlays: dict,
    ticker: str,
    config: dict,
) -> dict[str, dict]:
    source_meta = _ai_candidate_source_meta_v1864s()
    out: dict[str, dict] = {}
    for source_name in evidence or []:
        data = {}
        if source_name == "Finansavisen":
            data = (overlays.get("finansavisen") or {}).get(ticker) or {}
            data_date = (
                data.get("finansavisen_bjellesau_latest_date")
                or data.get("latest_date")
                or source_meta.get(source_name, {}).get("data_date")
            )
        elif source_name == "Oljefond/NBIM":
            data = (overlays.get("nbim") or {}).get(ticker) or {}
            data_date = data.get("nbim_as_of") or data.get("source_as_of") or source_meta.get(source_name, {}).get("data_date")
        elif source_name == "Folketrygdfondet":
            data = (overlays.get("folketrygdfondet") or {}).get(ticker) or {}
            data_date = data.get("folketrygdfondet_as_of") or data.get("source_as_of") or source_meta.get(source_name, {}).get("data_date")
        else:
            data_date = ""
        out[source_name] = _ai_candidate_source_freshness_v1864s(source_name, data_date, config)
    return out


def _ai_candidate_signal_breakdown_v1864r(
    item: dict,
    evidence: list[str],
    risk: str,
    config: dict,
    source_freshness: dict[str, dict] | None = None,
) -> dict:
    signals = _ai_candidate_signal_scores_v1864r(item, config)
    score = _ai_candidate_weighted_signal_score_v1864r(signals, config)
    score *= _ai_candidate_num_v1864q(config, "market_score_weight")
    base_before_support = score
    source_support_mode = _ai_candidate_source_support_mode_v1864u(config)
    source_score_enabled = _ai_candidate_source_support_scoring_v1864u(config)
    source_bonus_map = {
        "Finansavisen": "finansavisen_bonus",
        "Oljefond/NBIM": "nbim_bonus",
        "Folketrygdfondet": "folketrygdfondet_bonus",
    }
    scoring_sources: list[str] = []
    stale_source_flags: list[str] = []
    for source_name, bonus_key in source_bonus_map.items():
        if source_name in evidence:
            freshness = (source_freshness or {}).get(source_name) or _ai_candidate_source_freshness_v1864s(source_name, "", config)
            bonus_factor = max(0.0, min(1.0, float(freshness.get("bonus_factor") or 0.0)))
            if source_score_enabled and bonus_factor > 0:
                score += _ai_candidate_num_v1864q(config, bonus_key) * bonus_factor
                if freshness.get("counts_for_multi", True):
                    scoring_sources.append(source_name)
            elif source_score_enabled and freshness.get("flag"):
                stale_source_flags.append(str(freshness.get("flag")))
    if source_score_enabled and len(scoring_sources if _ai_candidate_bool_v1864r(config, "exclude_old_sources_from_multi_bonus") else [item for item in evidence if item]) >= 2:
        score += _ai_candidate_num_v1864q(config, "multi_source_bonus")
    if source_score_enabled and stale_source_flags and _ai_candidate_num_v1864q(config, "old_source_penalty") > 0:
        score -= _ai_candidate_num_v1864q(config, "old_source_penalty")

    flags: list[str] = list(stale_source_flags)
    climate_effect = _ai_candidate_market_climate_effect_v1865(config)
    if climate_effect.get("available") and climate_effect.get("mode") == "Bruk i score":
        score += float(climate_effect.get("delta") or 0.0)
        if climate_effect.get("cap") is not None:
            score = min(score, float(climate_effect.get("cap") or score))
    for climate_flag in climate_effect.get("flags") or []:
        if str(climate_flag).lower().startswith("svakt"):
            flags.append(str(climate_flag))
    blockers: list[str] = []
    snapshot = signals.get("snapshot") or {}
    if _ai_candidate_bool_v1864r(config, "require_above_200dma") and snapshot.get("above_200dma") is False:
        blockers.append("Under 200-dagers snitt")
    if _ai_candidate_bool_v1864r(config, "warn_below_50dma") and snapshot.get("above_50dma") is False:
        flags.append("Under 50-dagers snitt")
    debt = item.get("debt_to_equity")
    try:
        debt_number = float(debt)
    except Exception:
        debt_number = None
    if _ai_candidate_bool_v1864r(config, "warn_high_debt") and debt_number is not None and debt_number > _ai_candidate_num_v1864q(config, "max_debt_to_equity"):
        flags.append("Hoy gjeld")
        score -= _ai_candidate_num_v1864q(config, "hard_guard_penalty")
    revenue_growth = item.get("revenue_growth")
    try:
        revenue_growth_number = float(revenue_growth)
    except Exception:
        revenue_growth_number = None
    if _ai_candidate_bool_v1864r(config, "warn_falling_growth") and revenue_growth_number is not None and revenue_growth_number < 0:
        flags.append("Fallende omsetnings-/resultatvekst")
        score -= _ai_candidate_num_v1864q(config, "hard_guard_penalty")
    avg_volume = snapshot.get("avg_volume_20")
    if _ai_candidate_bool_v1864r(config, "warn_weak_liquidity") and avg_volume is not None and avg_volume < _ai_candidate_num_v1864q(config, "min_avg_volume"):
        flags.append("Svak likviditet")
    days_old = snapshot.get("last_price_days_old")
    if _ai_candidate_bool_v1864r(config, "warn_stale_data") and days_old is not None and days_old > _ai_candidate_num_v1864q(config, "stale_data_days"):
        flags.append("Gammel kursdata")
    positive_threshold = _ai_candidate_num_v1864q(config, "signal_positive_threshold")
    family_scores = _ai_candidate_signal_family_scores_v1864t(signals)
    family_labels = {
        "momentum": "Momentum / relativ styrke",
        "estimate": "Estimatløft",
        "insider": "Innsider / eiertrykk",
        "growth": "Vekst",
        "technical": "Teknisk trend",
        "volume": "Volumbrudd",
        "result_shock": "Resultatsjokk",
        "sector_leader": "Sektorleder",
        "short_squeeze": "Short squeeze",
    }
    active_weight_keys = list(_ai_candidate_active_search_weights_v1864t(config).keys())
    strong_signals = [
        family_labels.get(key, key)
        for key in active_weight_keys
        if float(family_scores.get(key) or 0.0) >= positive_threshold
    ]
    if _ai_candidate_bool_v1864r(config, "warn_single_signal") and len(active_weight_keys) > 1 and len(strong_signals) <= 1:
        flags.append("Kun ett sterkt signal" if strong_signals else "Ingen sterke signaler")
    missing = []
    if signals.get("estimate_missing"):
        missing.append("Estimatdata mangler")
    if signals.get("insider_missing"):
        missing.append("Insiderdata mangler")
    if signals.get("growth_missing"):
        missing.append("Vekstdata mangler")
    if _ai_candidate_special_search_v1864t(config) == "Short squeeze" and signals.get("short_missing"):
        missing.append("Short-data mangler")
    if climate_effect.get("mode") != "Av":
        if not climate_effect.get("available"):
            missing.extend(climate_effect.get("missing") or [])
        elif climate_effect.get("missing"):
            missing.append("Markedsklima delvis: " + ", ".join(str(x) for x in climate_effect.get("missing") or []))

    risk_text = str(risk or "").lower()
    if "høy" in risk_text or "hoy" in risk_text or "high" in risk_text:
        score -= _ai_candidate_num_v1864q(config, "high_risk_penalty")
    elif "middels" in risk_text or "medium" in risk_text:
        score -= _ai_candidate_num_v1864q(config, "medium_risk_penalty")
    if blockers:
        score = min(score, _ai_candidate_num_v1864q(config, "hard_guard_score_cap"))
    return {
        "score": round(_ai_candidate_clamp_v1864r(score), 2),
        "base_signal_score": round(base_before_support, 2),
        "signals": signals,
        "family_scores": family_scores,
        "search_label": _ai_candidate_search_label_v1864t(config),
        "search_weights": _ai_candidate_search_weight_label_v1864t(config),
        "source_support_mode": source_support_mode,
        "strong_signals": strong_signals,
        "flags": flags,
        "blockers": blockers,
        "missing": missing,
        "source_freshness": source_freshness or {},
        "fresh_evidence": scoring_sources,
        "historical_evidence": [name for name in (evidence or []) if name not in scoring_sources],
        "market_climate": climate_effect,
    }


def _ai_candidate_adjusted_score_v1864q(base_score: float, evidence: list[str], risk: str, config: dict) -> float:
    score = float(base_score or 0.0) * _ai_candidate_num_v1864q(config, "market_score_weight")
    source_bonus_map = {
        "Finansavisen": "finansavisen_bonus",
        "Oljefond/NBIM": "nbim_bonus",
        "Folketrygdfondet": "folketrygdfondet_bonus",
    }
    for source_name, bonus_key in source_bonus_map.items():
        if source_name in evidence:
            score += _ai_candidate_num_v1864q(config, bonus_key)
    if len([item for item in evidence if item]) >= 2:
        score += _ai_candidate_num_v1864q(config, "multi_source_bonus")
    risk_text = str(risk or "").lower()
    if "høy" in risk_text or "hoy" in risk_text or "high" in risk_text:
        score -= _ai_candidate_num_v1864q(config, "high_risk_penalty")
    elif "middels" in risk_text or "medium" in risk_text:
        score -= _ai_candidate_num_v1864q(config, "medium_risk_penalty")
    return round(max(0.0, min(10.0, score)), 2)


def _ai_candidate_import_tickers_v1864l(source: str) -> list[str]:
    sources = set(_ai_candidate_source_list_v1864q(source))
    tickers: list[str] = []
    if "Finansavisen" in sources:
        try:
            from finansavisen_bjellesau import build_finansavisen_overlay

            tickers.extend(list((build_finansavisen_overlay() or {}).keys()))
        except Exception:
            pass
    if "Oljefond/NBIM" in sources:
        try:
            from nbim_radar import load_nbim_overlay

            tickers.extend(list((load_nbim_overlay() or {}).keys()))
        except Exception:
            pass
    if "Folketrygdfondet" in sources:
        try:
            from folketrygdfondet import load_folketrygdfondet_overlay

            tickers.extend(list((load_folketrygdfondet_overlay() or {}).keys()))
        except Exception:
            pass
    return _ai_candidate_dedupe_tickers_v1864l(tickers)


def _ai_candidate_source_tickers_v1864l(source: str, market: str, limit: int, manual_text: str = "") -> list[str]:
    return _ai_candidate_source_tickers_multi_v1864q(_ai_candidate_source_list_v1864q(source), market, limit, manual_text)


def _ai_candidate_source_tickers_multi_v1864q(sources, market: str, limit: int, manual_text: str = "") -> list[str]:
    source_list = _ai_candidate_source_list_v1864q(sources)
    limit = max(1, min(int(limit or 30), 250))
    tickers: list[str] = []
    if "Manuell liste" in source_list:
        tickers.extend(parse_manual_tickers(manual_text))
    if "Marked" in source_list:
        tickers.extend(resolve_universe_tickers([market], max_count=limit))
    if AI_CANDIDATE_FMP_SOURCE_LABEL_V1864Y in source_list:
        try:
            tickers.extend(fmp_candidate_tickers(market=market, limit=limit))
        except Exception:
            pass
    import_sources = [source for source in source_list if source in AI_CANDIDATE_IMPORT_SOURCES_V1864Q]
    if import_sources:
        tickers.extend(_ai_candidate_import_tickers_v1864l(import_sources))
    return _ai_candidate_dedupe_tickers_v1864l(tickers)[:limit]


def _ai_candidate_overlay_maps_v1864l() -> dict:
    maps = {"finansavisen": {}, "nbim": {}, "folketrygdfondet": {}}
    try:
        from finansavisen_bjellesau import build_finansavisen_overlay

        maps["finansavisen"] = build_finansavisen_overlay() or {}
    except Exception:
        pass
    try:
        from nbim_radar import load_nbim_overlay

        maps["nbim"] = load_nbim_overlay() or {}
    except Exception:
        pass
    try:
        from folketrygdfondet import load_folketrygdfondet_overlay

        maps["folketrygdfondet"] = load_folketrygdfondet_overlay() or {}
    except Exception:
        pass
    return maps


def _ai_candidate_source_status_v1864l(config: dict | None = None) -> list[dict]:
    config = config or _ai_candidate_load_evaluation_config_v1864q()
    rows = [{
        "Kilde": "Marked",
        "Oppdatert": "Ny kjøring når testen kjøres",
        "Kildedato": "na",
        "Tickere": "Valgt marked",
        "Databruk": "Fersk score/kurs-run",
    }]
    climate = _ai_candidate_market_climate_compact_v1865(config)
    rows.append({
        "Kilde": "Markedsklima",
        "Oppdatert": climate.get("created_at") or ("Ikke oppdatert" if not climate.get("available") else ""),
        "Kildedato": climate.get("created_at") or "Snapshot mangler",
        "Tickere": "Makro/proxyer",
        "Databruk": f"{climate.get('mode')} | {climate.get('summary')}",
    })
    meta = _ai_candidate_source_meta_v1864s()
    try:
        from finansavisen_bjellesau import finansavisen_status

        status = finansavisen_status() or {}
        data_date = meta.get("Finansavisen", {}).get("data_date") or ""
        freshness = _ai_candidate_source_freshness_v1864s("Finansavisen", data_date, config)
        rows.append({
            "Kilde": "Finansavisen",
            "Oppdatert": status.get("updated_at") or "Ikke importert",
            "Kildedato": data_date or "Ikke importert",
            "Tickere": str(status.get("overlay_tickers") or 0),
            "Databruk": f"{freshness.get('status')} | bonusfaktor {float(freshness.get('bonus_factor') or 0):.2f}",
        })
    except Exception:
        rows.append({"Kilde": "Finansavisen", "Oppdatert": "Ukjent", "Kildedato": "Ukjent", "Tickere": "0", "Databruk": "Lokalt importert overlay"})
    try:
        from settings_store import load_settings
        from nbim_radar import NBIM_OVERLAY_SETTINGS_KEY
        from folketrygdfondet import FOLKETRYGDFONDET_OVERLAY_SETTINGS_KEY

        settings = load_settings() or {}
        for label, key in [("Oljefond/NBIM", NBIM_OVERLAY_SETTINGS_KEY), ("Folketrygdfondet", FOLKETRYGDFONDET_OVERLAY_SETTINGS_KEY)]:
            raw = settings.get(key) if isinstance(settings, dict) else {}
            overlay = raw.get("overlay") if isinstance(raw, dict) else {}
            saved_rows = raw.get("rows") if isinstance(raw, dict) and isinstance(raw.get("rows"), list) else []
            ticker_text = str(len(overlay or {}) if isinstance(overlay, dict) else 0)
            if label == "Folketrygdfondet" and saved_rows:
                ticker_text = f"{len(overlay or {})} match / {len(saved_rows)} rader"
            data_date = meta.get(label, {}).get("data_date") or ""
            freshness = _ai_candidate_source_freshness_v1864s(label, data_date, config)
            rows.append({
                "Kilde": label,
                "Oppdatert": (raw.get("updated_at") if isinstance(raw, dict) else "") or "Ikke importert",
                "Kildedato": data_date or "Kildedato mangler",
                "Tickere": ticker_text,
                "Databruk": f"{freshness.get('status')} | bonusfaktor {float(freshness.get('bonus_factor') or 0):.2f}",
            })
    except Exception:
        rows.append({"Kilde": "Oljefond/NBIM", "Oppdatert": "Ukjent", "Kildedato": "Ukjent", "Tickere": "0", "Databruk": "Lokalt importert overlay"})
        rows.append({"Kilde": "Folketrygdfondet", "Oppdatert": "Ukjent", "Kildedato": "Ukjent", "Tickere": "0", "Databruk": "Lokalt importert overlay"})
    try:
        from runtime_env import data_source_env_status

        env_status = data_source_env_status() or {}
        rows.append({
            "Kilde": "Ferske AI-signaler",
            "Oppdatert": "Ved Kjør test",
            "Kildedato": "Live når nøkkel finnes",
            "Tickere": f"inntil {AI_CANDIDATE_LIVE_SIGNAL_LIMIT_V1864X} grovkandidater",
            "Databruk": "Finnhub og/eller FMP ferske signaler" if (env_status.get("finnhub_key") or env_status.get("fmp_key")) else "FINNHUB_API_KEY og FMP_API_KEY mangler",
        })
        fmp_status = fmp_api_status() or {}
        rows.append({
            "Kilde": AI_CANDIDATE_FMP_SOURCE_LABEL_V1864Y,
            "Oppdatert": "Ved Kjør test" if fmp_status.get("has_key") else "Ikke aktiv",
            "Kildedato": "Live API",
            "Tickere": "Bredt live-univers fra aktivt handlet-liste",
            "Databruk": "FMP_API_KEY aktiv: estimater, price target, earnings, insider og bredere tickerunivers" if fmp_status.get("has_key") else "FMP_API_KEY mangler",
        })
    except Exception:
        rows.append({
            "Kilde": "Ferske AI-signaler",
            "Oppdatert": "Ukjent",
            "Kildedato": "Ukjent",
            "Tickere": "0",
            "Databruk": "Signalstatus kunne ikke kontrolleres",
        })
    return rows


def _ai_candidate_previous_rank_map_v1864m() -> dict[str, dict]:
    previous = st.session_state.get("ai_candidate_test_last_result_v1864l") or {}
    if not isinstance(previous, dict) or not previous.get("rows"):
        try:
            from services.storage_service import get_storage_service

            previous = get_storage_service().read_json("analysis_snapshots/ai_candidate_test_latest.json", {}) or {}
        except Exception:
            previous = {}
    out: dict[str, dict] = {}
    for row in previous.get("rows") or []:
        if not isinstance(row, dict):
            continue
        ticker = normalize_user_ticker(row.get("Ticker") or row.get("ticker"))
        if ticker:
            out[ticker] = dict(row)
    return out


def _ai_candidate_change_label_v1864m(ticker: str, rank: int, score_num: float, previous_map: dict[str, dict]) -> str:
    previous = previous_map.get(ticker) or {}
    if not previous:
        return "Ny"
    try:
        old_rank = int(previous.get("Rank") or previous.get("rank") or 0)
    except Exception:
        old_rank = 0
    try:
        old_score = float(previous.get("Score") or previous.get("score") or 0.0)
    except Exception:
        old_score = 0.0
    parts: list[str] = []
    if old_rank > 0:
        delta = old_rank - int(rank)
        if delta > 0:
            parts.append(f"Opp {delta}")
        elif delta < 0:
            parts.append(f"Ned {abs(delta)}")
        else:
            parts.append("Uendret rank")
    if old_score:
        score_delta = round(float(score_num or 0.0) - old_score, 2)
        if abs(score_delta) >= 0.05:
            parts.append(f"score {score_delta:+.2f}")
    return " / ".join(parts) or "Uendret"


def _ai_candidate_action_label_v1864m(raw_label: str, score_num: float, evaluation_config: dict | None = None, confidence=None) -> str:
    config = evaluation_config or AI_CANDIDATE_EVALUATION_DEFAULTS_V1864Q
    label = str(raw_label or "").strip()
    normalized = label.upper()
    if "SELL" in normalized or "SELG" in normalized or "UNNG" in normalized:
        return "Unngå"
    confidence_num = _ai_candidate_confidence_number_v1864q(confidence)
    min_conf = _ai_candidate_num_v1864q(config, "min_confidence_for_strong")
    if score_num >= _ai_candidate_num_v1864q(config, "strong_threshold") and (not confidence_num or confidence_num >= min_conf):
        return "Sterk kandidat"
    if score_num >= _ai_candidate_num_v1864q(config, "consider_threshold"):
        return "Vurder"
    if score_num >= _ai_candidate_num_v1864q(config, "wait_threshold"):
        return "Vent"
    return label or "Unngå"


def _ai_candidate_source_strength_v1864m(evidence: list[str], source_freshness: dict | None = None) -> str:
    if not evidence:
        return "Marked"
    freshness = source_freshness or {}
    fresh = [name for name in evidence if float((freshness.get(name) or {}).get("bonus_factor") or 0.0) > 0]
    historical = [name for name in evidence if name not in fresh]
    if len(fresh) >= 2:
        return "Fersk sterk"
    if len(fresh) == 1 and historical:
        return "Fersk + historisk"
    if len(fresh) == 1:
        return "Fersk støtte"
    return "Historisk støtte"


def _ai_candidate_listing_v1864m(ticker: str, item: dict, selected_market: str) -> dict[str, str]:
    try:
        meta = resolve_security_metadata(ticker, item)
        listing = infer_security_listing(ticker, {**dict(item or {}), **dict(meta or {})})
    except Exception:
        listing = infer_security_listing(ticker, {"ticker": ticker})
    country = str(listing.get("country") or "").strip() or "Ukjent"
    actual_market = str(listing.get("market") or "").strip() or str(item.get("market") or selected_market or "").strip()
    if actual_market in {"", "Alle", "Norden", "Dataunderlag", "AI kildegrunnlag", "Kombiner kilder"}:
        actual_market = country
    return {
        "land": country,
        "market": actual_market or country,
        "exchange": str(listing.get("exchange") or "").strip() or "Ukjent",
    }


def _ai_candidate_sector_v1864t(ticker: str, item: dict) -> str:
    for key in ("sector", "industry", "Sektor", "Bransje"):
        value = str((item or {}).get(key) or "").strip()
        if value:
            return value
    try:
        meta = resolve_security_metadata(ticker, item or {}) or {}
        for key in ("sector", "industry", "Sektor", "Bransje"):
            value = str(meta.get(key) or "").strip()
            if value:
                return value
    except Exception:
        pass
    return "Ukjent"


def _ai_candidate_first_value_v1864w(item: dict, *keys):
    for key in keys:
        if not key:
            continue
        value = (item or {}).get(key)
        if value not in (None, ""):
            return value
    return None


def _ai_candidate_float_value_v1864w(value):
    try:
        if value in (None, ""):
            return None
        return float(value)
    except Exception:
        return None


def _ai_candidate_pct_text_v1864w(value, *, decimals: int = 1) -> str:
    number = _ai_candidate_float_value_v1864w(value)
    if number is None:
        return "-"
    if abs(number) <= 2.0:
        number *= 100.0
    return f"{number:+.{decimals}f}%"


def _ai_candidate_source_date_text_v1864w(source_freshness: dict | None) -> str:
    items = []
    for source_name, meta in (source_freshness or {}).items():
        date_text = str((meta or {}).get("data_date") or "").strip()
        status = str((meta or {}).get("status") or "").strip()
        if date_text or status:
            items.append(f"{source_name}: {date_text or status}")
    return ", ".join(items) or "-"


def _ai_candidate_evidence_entry_v1864w(priority: int, funn: str, value: str, score, source: str, date: str, status: str) -> dict:
    score_text = "-"
    try:
        if score not in (None, ""):
            score_text = f"{float(score):.2f}"
    except Exception:
        score_text = str(score or "-")
    return {
        "Prioritet": int(priority),
        "Funn": str(funn or "-"),
        "Verdi": str(value or "-"),
        "Poengbidrag": score_text,
        "Kilde": str(source or "-"),
        "Dato": str(date or "-"),
        "Status": str(status or "-"),
    }


def _ai_candidate_evidence_line_v1864w(entry: dict) -> str:
    return (
        f"{entry.get('Prioritet')}. {entry.get('Funn')}: {entry.get('Verdi')} "
        f"(score {entry.get('Poengbidrag')}; kilde {entry.get('Kilde')}; dato {entry.get('Dato')}; status {entry.get('Status')})"
    )


def _ai_candidate_evidence_summary_v1864w(entries: list[dict], *, limit: int = 4) -> str:
    if not entries:
        return "-"
    return " | ".join(_ai_candidate_evidence_line_v1864w(entry) for entry in entries[:limit])


def _ai_candidate_evidence_status_v1864w(entries: list[dict]) -> str:
    if not entries:
        return "Ingen konkret bevisliste"
    statuses = []
    for entry in entries:
        status = str(entry.get("Status") or "").strip()
        if status and status not in statuses:
            statuses.append(status)
    return "; ".join(statuses[:3]) or "Bevis vurdert"


def _ai_candidate_result_shock_evidence_v1864w(item: dict, signals: dict, family_scores: dict, source_freshness: dict | None) -> list[dict]:
    actual_eps = _ai_candidate_first_value_v1864w(item, "eps_actual", "actual_eps", "earnings_actual_eps", "reported_eps")
    expected_eps = _ai_candidate_first_value_v1864w(item, "eps_expected", "eps_estimate", "estimated_eps", "consensus_eps")
    actual_revenue = _ai_candidate_first_value_v1864w(item, "revenue_actual", "actual_revenue", "reported_revenue")
    expected_revenue = _ai_candidate_first_value_v1864w(item, "revenue_expected", "revenue_estimate", "estimated_revenue", "consensus_revenue")
    eps_surprise = _ai_candidate_first_value_v1864w(item, "eps_surprise_pct", "earnings_surprise_pct", "surprise_pct")
    revenue_surprise = _ai_candidate_first_value_v1864w(item, "revenue_surprise_pct", "sales_surprise_pct")
    result_date = _ai_candidate_first_value_v1864w(item, "earnings_date", "result_date", "report_date", "latest_earnings_date")
    guidance = _ai_candidate_first_value_v1864w(item, "guidance", "guidance_change", "guidance_status", "outlook")
    ret_1m = _ai_candidate_pct_text_v1864w(item.get("ret_1m"))
    snapshot = signals.get("snapshot") or {}
    volume_text = (
        f"vol/20d {_ai_candidate_ratio_text_v1864u(snapshot.get('volume_ratio_20'))}, "
        f"vol/50d {_ai_candidate_ratio_text_v1864u(snapshot.get('volume_ratio_50'))}"
    )
    eps_confirmed = eps_surprise not in (None, "") or (actual_eps not in (None, "") and expected_eps not in (None, ""))
    revenue_confirmed = revenue_surprise not in (None, "") or (actual_revenue not in (None, "") and expected_revenue not in (None, ""))
    guidance_confirmed = guidance not in (None, "")
    confirmed = bool(eps_confirmed or revenue_confirmed or guidance_confirmed)
    source_date = str(result_date or _ai_candidate_source_date_text_v1864w(source_freshness))
    if not confirmed:
        return [
            _ai_candidate_evidence_entry_v1864w(
                1,
                "Resultatsjokk ikke bekreftet",
                "EPS/omsetningssurprise mangler; score bruker teknisk reaksjon, estimat-/vekstscore og volum som proxy",
                family_scores.get("result_shock"),
                "Marked/proxy",
                source_date,
                "Ikke bekreftet fundamentalt",
            ),
            _ai_candidate_evidence_entry_v1864w(
                2,
                "Kursreaksjon etter mulig katalysator",
                f"1m {ret_1m}; momentum {family_scores.get('momentum', '-')}",
                family_scores.get("momentum"),
                "Marked",
                "-",
                "Teknisk proxy",
            ),
            _ai_candidate_evidence_entry_v1864w(
                3,
                "Volumreaksjon",
                volume_text,
                family_scores.get("volume"),
                "Marked",
                "-",
                "Volumproxy",
            ),
        ]
    value_bits = []
    if actual_eps not in (None, "") or expected_eps not in (None, ""):
        value_bits.append(f"EPS {actual_eps if actual_eps not in (None, '') else '?'} vs {expected_eps if expected_eps not in (None, '') else '?'}")
    if eps_surprise not in (None, ""):
        value_bits.append(f"EPS surprise {_ai_candidate_pct_text_v1864w(eps_surprise)}")
    if actual_revenue not in (None, "") or expected_revenue not in (None, ""):
        value_bits.append(f"Omsetning {actual_revenue if actual_revenue not in (None, '') else '?'} vs {expected_revenue if expected_revenue not in (None, '') else '?'}")
    if revenue_surprise not in (None, ""):
        value_bits.append(f"Omsetningssurprise {_ai_candidate_pct_text_v1864w(revenue_surprise)}")
    if guidance not in (None, ""):
        value_bits.append(f"Guiding {guidance}")
    return [
        _ai_candidate_evidence_entry_v1864w(
            1,
            "Bekreftet resultatsjokk",
            " | ".join(value_bits) or "Resultatavvik funnet",
            family_scores.get("result_shock"),
            "Resultat/estimat",
            source_date,
            "Bekreftet",
        ),
        _ai_candidate_evidence_entry_v1864w(
            2,
            "Kurs- og volumreaksjon",
            f"1m {ret_1m}; {volume_text}",
            family_scores.get("momentum"),
            "Marked",
            "-",
            "Bekreftende markedsreaksjon",
        ),
    ]


def _ai_candidate_family_evidence_v1864w(
    family_key: str,
    item: dict,
    breakdown: dict,
    evidence: list[str],
    config: dict,
    source_freshness: dict | None,
) -> list[dict]:
    signals = breakdown.get("signals") or {}
    family_scores = breakdown.get("family_scores") or {}
    snapshot = signals.get("snapshot") or {}
    source_text = ", ".join(evidence) if evidence else "Marked"
    source_date = _ai_candidate_source_date_text_v1864w(source_freshness)
    if family_key == "result_shock":
        return _ai_candidate_result_shock_evidence_v1864w(item, signals, family_scores, source_freshness)
    if family_key == "momentum":
        return [
            _ai_candidate_evidence_entry_v1864w(
                0,
                "Momentum / relativ styrke",
                f"1m {_ai_candidate_pct_text_v1864w(item.get('ret_1m'))}, 3m {_ai_candidate_pct_text_v1864w(item.get('ret_3m'))}, 6m {_ai_candidate_pct_text_v1864w(item.get('ret_6m'))}; RS {signals.get('relative_strength', '-')}",
                family_scores.get("momentum"),
                "Marked",
                "-",
                "Aktivt hovedsignal",
            ),
            _ai_candidate_evidence_entry_v1864w(
                0,
                "Trendfilter",
                f"MA50 {_ai_candidate_bool_text_v1864u(snapshot.get('above_50dma'))}, MA200 {_ai_candidate_bool_text_v1864u(snapshot.get('above_200dma'))}, 52u {_ai_candidate_metric_text_v1864u(snapshot.get('pct_of_52w_high'), 1, '%')}",
                signals.get("technical_trend"),
                "Marked",
                "-",
                "Teknisk bekreftelse",
            ),
        ]
    if family_key == "estimate":
        missing = bool(signals.get("estimate_missing"))
        return [_ai_candidate_evidence_entry_v1864w(
            0,
            "Estimatløft",
            "Ingen konkrete estimatrevisjoner/analytikerkonsensus funnet" if missing else _ai_candidate_estimate_evidence_text_v1864x(item, signals),
            family_scores.get("estimate"),
            item.get("live_signal_sources") or source_text,
            source_date,
            item.get("estimate_signal_status") or ("Mangler estimatdata" if missing else "Estimatdata funnet"),
        )]
    if family_key == "insider":
        missing = bool(signals.get("insider_missing"))
        latest_date = _ai_candidate_first_value_v1864w(item, "insider_latest_date", "latest_insider_date")
        value = "Ingen konkrete innside-/eiertransaksjoner funnet" if missing else _ai_candidate_insider_evidence_text_v1864x(item)
        return [_ai_candidate_evidence_entry_v1864w(
            0,
            "Innsider / eiertrykk",
            value,
            family_scores.get("insider"),
            item.get("live_signal_sources") or source_text,
            str(latest_date or source_date),
            item.get("insider_signal_status") or ("Mangler insiderdata" if missing else "Eiertrykk funnet"),
        )]
    if family_key == "estimate":
        missing = bool(signals.get("estimate_missing"))
        return [_ai_candidate_evidence_entry_v1864w(
            0,
            "Estimatløft",
            "Ingen konkrete estimatrevisjoner funnet" if missing else f"Estimatløftscore {signals.get('estimate_revisions', '-')}",
            family_scores.get("estimate"),
            source_text,
            source_date,
            "Mangler estimatdata" if missing else "Estimatdata funnet",
        )]
    if family_key == "insider":
        missing = bool(signals.get("insider_missing"))
        latest_type = _ai_candidate_first_value_v1864w(item, "insider_latest_type", "latest_insider_type")
        latest_date = _ai_candidate_first_value_v1864w(item, "insider_latest_date", "latest_insider_date")
        latest_value = _ai_candidate_first_value_v1864w(item, "insider_latest_value", "insider_value", "insider_amount")
        value = "Ingen konkrete innside-/eiertransaksjoner funnet" if missing else f"Siste {latest_type or 'transaksjon'} {latest_value or ''}".strip()
        return [_ai_candidate_evidence_entry_v1864w(
            0,
            "Innsider / eiertrykk",
            value,
            family_scores.get("insider"),
            source_text,
            str(latest_date or source_date),
            "Mangler insiderdata" if missing else "Eiertrykk funnet",
        )]
    if family_key == "growth":
        growth_value = _ai_candidate_first_value_v1864w(item, "revenue_growth", "sales_growth", "earnings_growth", "profit_growth")
        missing = bool(signals.get("growth_missing"))
        return [_ai_candidate_evidence_entry_v1864w(
            0,
            "Vekstakselerasjon",
            "Vekstdata mangler" if missing else f"Vekst {growth_value if growth_value not in (None, '') else signals.get('growth', '-')}",
            family_scores.get("growth"),
            source_text,
            source_date,
            "Mangler vekstdata" if missing else "Vekstdata funnet",
        )]
    if family_key == "technical":
        return [_ai_candidate_evidence_entry_v1864w(
            0,
            "Teknisk trend",
            _ai_candidate_technical_evidence_text_v1864u(snapshot, config),
            family_scores.get("technical"),
            "Marked",
            "-",
            "Teknisk filter",
        )]
    if family_key == "volume":
        return [_ai_candidate_evidence_entry_v1864w(
            0,
            "Volumbrudd",
            f"Volum siste {_ai_candidate_metric_text_v1864u(snapshot.get('last_volume'), 0)}, vol/20d {_ai_candidate_ratio_text_v1864u(snapshot.get('volume_ratio_20'))}, vol/50d {_ai_candidate_ratio_text_v1864u(snapshot.get('volume_ratio_50'))}",
            family_scores.get("volume"),
            "Marked",
            "-",
            "Volumbekreftelse",
        )]
    if family_key == "sector_leader":
        return [_ai_candidate_evidence_entry_v1864w(
            0,
            "Sektorleder",
            f"Slår marked {item.get('beats_market') or item.get('market_relative_note') or 'benchmark mangler'}; slår sektor {item.get('beats_sector') or item.get('sector_relative_note') or 'sektordata mangler'}",
            family_scores.get("sector_leader"),
            "Marked/sektor",
            "-",
            "Relativ rangering",
        )]
    if family_key == "short_squeeze":
        short_value = _ai_candidate_first_value_v1864w(item, "short_interest", "short_interest_pct", "days_to_cover", "short_squeeze_score")
        missing = bool(signals.get("short_missing"))
        return [_ai_candidate_evidence_entry_v1864w(
            0,
            "Short squeeze",
            "Short-data mangler; bruker volum/momentum som proxy" if missing else f"Short/cover {short_value}",
            family_scores.get("short_squeeze"),
            "Short/marked",
            "-",
            "Mangler short-data" if missing else "Shortdata funnet",
        )]
    return [_ai_candidate_evidence_entry_v1864w(
        0,
        family_key,
        f"Score {family_scores.get(family_key, '-')}",
        family_scores.get(family_key),
        source_text,
        source_date,
        "Vurdert",
    )]


def _ai_candidate_selection_evidence_v1864w(
    item: dict,
    breakdown: dict,
    evidence: list[str],
    config: dict,
    source_freshness: dict | None = None,
) -> list[dict]:
    weights = _ai_candidate_active_search_weights_v1864t(config)
    ordered = sorted(weights.items(), key=lambda pair: float(pair[1] or 0.0), reverse=True)
    entries: list[dict] = []
    for family_key, _weight in ordered:
        entries.extend(_ai_candidate_family_evidence_v1864w(family_key, item, breakdown, evidence, config, source_freshness))
    for idx, entry in enumerate(entries, start=1):
        entry["Prioritet"] = idx
    return entries[:8]


def _ai_candidate_score_explanation_v1864m(score_num: float, confidence, risk: str, evidence: list[str], change: str, breakdown: dict | None = None) -> str:
    bits = [f"Score {score_num:.2f}" if score_num else "Score mangler"]
    if isinstance(breakdown, dict):
        signals = breakdown.get("signals") or {}
        if breakdown.get("search_label"):
            bits.append(f"søk {breakdown.get('search_label')}")
        if breakdown.get("search_weights"):
            bits.append(f"vekter {breakdown.get('search_weights')}")
        climate = breakdown.get("market_climate") or {}
        if climate and climate.get("mode") != "Av":
            delta = climate.get("delta")
            delta_text = f"{float(delta):+.2f}" if isinstance(delta, (int, float)) else str(delta or "0")
            bits.append(f"markedsklima {climate.get('label', '-')}, effekt {delta_text}")
        bits.append(
            "signaler "
            + ", ".join([
                f"RS {float(signals.get('relative_strength') or 0):.1f}",
                f"Est {float(signals.get('estimate_revisions') or 0):.1f}",
                f"Ins {float(signals.get('insider_buying') or 0):.1f}",
                f"Vekst {float(signals.get('growth') or 0):.1f}",
                f"Trend {float(signals.get('technical_trend') or 0):.1f}",
                f"Vol {float(signals.get('volume_breakout') or 0):.1f}",
            ])
        )
    if confidence not in (None, ""):
        bits.append(f"confidence {confidence}")
    if risk and risk != "-":
        bits.append(f"risiko {risk}")
    bits.append("kilder " + (", ".join(evidence) if evidence else "marked"))
    if isinstance(breakdown, dict) and breakdown.get("source_freshness"):
        source_age_bits = []
        for source_name, meta in (breakdown.get("source_freshness") or {}).items():
            status = str(meta.get("status") or "")
            days = meta.get("days_old")
            suffix = f"{days}d" if isinstance(days, int) else "dato mangler"
            source_age_bits.append(f"{source_name} {status} {suffix}".strip())
        if source_age_bits:
            bits.append("kildealder " + ", ".join(source_age_bits))
    if isinstance(breakdown, dict) and breakdown.get("blockers"):
        bits.append("sperrer " + ", ".join(breakdown.get("blockers") or []))
    if isinstance(breakdown, dict) and breakdown.get("flags"):
        bits.append("varsler " + ", ".join(breakdown.get("flags") or []))
    if isinstance(breakdown, dict) and breakdown.get("missing"):
        bits.append("mangler " + ", ".join(breakdown.get("missing") or []))
    if change:
        bits.append(f"endring {change}")
    return " | ".join(bits)


def _ai_candidate_result_rows_v1864l(
    ranked_rows: list[dict],
    *,
    source: str,
    market: str,
    decide_candidate,
    previous_map: dict[str, dict] | None = None,
    selected_sources=None,
    evaluation_config: dict | None = None,
) -> list[dict]:
    overlays = _ai_candidate_overlay_maps_v1864l()
    source_list = _ai_candidate_source_list_v1864q(selected_sources or source)
    config = evaluation_config or AI_CANDIDATE_EVALUATION_DEFAULTS_V1864Q
    previous_map = previous_map or {}
    rows: list[dict] = []
    for idx, item in enumerate(ranked_rows or [], start=1):
        if not isinstance(item, dict):
            continue
        ticker = normalize_user_ticker(item.get("ticker") or item.get("symbol"))
        if not ticker:
            continue
        evidence = []
        if "Finansavisen" in source_list and ticker in overlays.get("finansavisen", {}):
            evidence.append("Finansavisen")
        if "Oljefond/NBIM" in source_list and ticker in overlays.get("nbim", {}):
            evidence.append("Oljefond/NBIM")
        if "Folketrygdfondet" in source_list and ticker in overlays.get("folketrygdfondet", {}):
            evidence.append("Folketrygdfondet")
        risk = item.get("risk") or item.get("risk_label") or item.get("shared_risk_label") or "-"
        source_freshness = _ai_candidate_evidence_freshness_v1864s(evidence, overlays, ticker, config)
        breakdown = _ai_candidate_signal_breakdown_v1864r(item, evidence, str(risk), config, source_freshness=source_freshness)
        score_num = float(breakdown.get("score") or 0.0)
        try:
            decision = decide_candidate(item)
            anbefaling = decision.get("action_now") or decision.get("label") or ""
        except Exception:
            anbefaling = ""
        if not anbefaling:
            anbefaling = "Følg med" if score_num >= 7.0 else "Vent" if score_num >= 5.5 else "Unngå"
        confidence = item.get("confidence") or item.get("system_confidence")
        if confidence in (None, ""):
            confidence = min(95, max(35, int(round(score_num * 10)))) if score_num else ""
        flags = list(breakdown.get("blockers") or []) + list(breakdown.get("flags") or [])
        alert = "Varsel" if score_num >= _ai_candidate_num_v1864q(config, "alert_threshold") or breakdown.get("fresh_evidence") or flags else ""
        listing = _ai_candidate_listing_v1864m(ticker, item, market)
        change = _ai_candidate_change_label_v1864m(ticker, idx, score_num, previous_map)
        source_strength = _ai_candidate_source_strength_v1864m(evidence, source_freshness)
        source_age = ", ".join(
            f"{name}: {(meta or {}).get('status')}"
            for name, meta in source_freshness.items()
        ) or "-"
        source_support_mode = breakdown.get("source_support_mode") or _ai_candidate_source_support_mode_v1864u(config)
        source_evidence_for_score = evidence if source_support_mode == "Bruk som støtte i score" else []
        climate_effect = breakdown.get("market_climate") or {}
        climate_delta = climate_effect.get("delta")
        try:
            climate_delta_text = f"{float(climate_delta):+.2f}"
        except Exception:
            climate_delta_text = "-"
        reason_bits = [_ai_candidate_source_label_v1864q(source_list)]
        if evidence:
            reason_bits.append("Kildebevis: " + ", ".join(evidence))
        if item.get("reason"):
            reason_bits.append(str(item.get("reason")))
        family_scores = breakdown.get("family_scores") or {}
        active_family_keys = set(_ai_candidate_active_search_weights_v1864t(config).keys())

        def _active_signal_value(family_key: str, value):
            return value if family_key in active_family_keys else "-"

        snapshot = (breakdown.get("signals") or {}).get("snapshot") or {}
        technical_evidence = _ai_candidate_technical_evidence_text_v1864u(snapshot, config)
        selection_evidence = _ai_candidate_selection_evidence_v1864w(item, breakdown, evidence, config, source_freshness)
        selection_summary = _ai_candidate_evidence_summary_v1864w(selection_evidence, limit=3)
        selection_full = " || ".join(_ai_candidate_evidence_line_v1864w(entry) for entry in selection_evidence) or "-"
        evidence_status = _ai_candidate_evidence_status_v1864w(selection_evidence)
        action_label = _ai_candidate_action_label_v1864m(anbefaling, score_num, config, confidence)
        if action_label == "Unngå":
            next_action = "Ikke send / avvis"
        elif action_label == "Vent":
            next_action = "Overvåk / vent"
        elif action_label in {"Sterk kandidat", "Vurder"}:
            next_action = "Send til vurdering/paper"
        else:
            next_action = "Overvåk / vent"
        rows.append({
            "Rank": idx,
            "Ticker": ticker,
            "Navn": item.get("name") or item.get("company") or ticker,
            "Land": listing.get("land") or "Ukjent",
            "Marked": listing.get("market") or item.get("market") or market,
            "Bors": listing.get("exchange") or "Ukjent",
            "Sektor": _ai_candidate_sector_v1864t(ticker, item),
            "Univers": market,
            "Signalmodus": breakdown.get("search_label") or _ai_candidate_search_label_v1864t(config),
            "Søkevekter": breakdown.get("search_weights") or _ai_candidate_search_weight_label_v1864t(config),
            "Klimanivå": _ai_candidate_market_climate_badge_v1866(climate_effect),
            "Klimaeffekt": climate_effect.get("effect_text") or climate_delta_text,
            "Klimatolkning": climate_effect.get("impact_text") or "-",
            "Markedsklima": climate_effect.get("summary") or "Ikke brukt",
            "Hvorfor med": " | ".join(reason_bits),
            "Utvalgsgrunnlag": selection_summary,
            "Bevisstatus": evidence_status,
            "Prioritert bevis": selection_full,
            "Ferskhet": "Ny run",
            "Kilder": ", ".join(evidence) if evidence else "Marked",
            "Kildealder": source_age,
            "Kildestyrke": source_strength,
            "Kildestøtte": source_support_mode,
            "Klimamodus": climate_effect.get("mode") or _ai_candidate_market_climate_mode_v1865(config),
            "Klimajustering": climate_delta_text,
            "Klimabevis": climate_effect.get("evidence") or "-",
            "Ferske signalkilder": item.get("live_signal_sources") or "-",
            "Signalstatus": item.get("live_signal_status") or "-",
            "Estimatgrunnlag": item.get("estimate_signal_detail") or "-",
            "Insidergrunnlag": item.get("insider_signal_detail") or "-",
            "Resultatkalender": item.get("earnings_signal_detail") or "-",
            "Momentumscore": _active_signal_value("momentum", family_scores.get("momentum")),
            "Estimatløftscore": _active_signal_value("estimate", family_scores.get("estimate")),
            "Eiertrykkscore": _active_signal_value("insider", family_scores.get("insider")),
            "Relativ styrke": _active_signal_value("momentum", breakdown.get("signals", {}).get("relative_strength")),
            "Estimatendringer": _active_signal_value("estimate", breakdown.get("signals", {}).get("estimate_revisions")),
            "Insiderkjop": _active_signal_value("insider", breakdown.get("signals", {}).get("insider_buying")),
            "Vekst": _active_signal_value("growth", breakdown.get("signals", {}).get("growth")),
            "Teknisk trend": _active_signal_value("technical", breakdown.get("signals", {}).get("technical_trend")),
            "Volumbrudd": _active_signal_value("volume", breakdown.get("signals", {}).get("volume_breakout")),
            "Resultatsjokk": _active_signal_value("result_shock", breakdown.get("signals", {}).get("result_shock")),
            "Teknisk bevis": technical_evidence,
            "Siste kurs": _ai_candidate_metric_text_v1864u(snapshot.get("last_close")),
            "52u høy": _ai_candidate_metric_text_v1864u(snapshot.get("high_52w")),
            "% av 52u": _ai_candidate_metric_text_v1864u(snapshot.get("pct_of_52w_high"), 1, "%"),
            "MA50": _ai_candidate_metric_text_v1864u(snapshot.get("ma50")),
            "MA200": _ai_candidate_metric_text_v1864u(snapshot.get("ma200")),
            "Over MA50": _ai_candidate_bool_text_v1864u(snapshot.get("above_50dma")),
            "Over MA200": _ai_candidate_bool_text_v1864u(snapshot.get("above_200dma")),
            "Volum siste": _ai_candidate_metric_text_v1864u(snapshot.get("last_volume"), 0),
            "Volum 20d": _ai_candidate_metric_text_v1864u(snapshot.get("avg_volume_20"), 0),
            "Volum 50d": _ai_candidate_metric_text_v1864u(snapshot.get("avg_volume_50"), 0),
            "Volum/20d": _ai_candidate_ratio_text_v1864u(snapshot.get("volume_ratio_20")),
            "Volum/50d": _ai_candidate_ratio_text_v1864u(snapshot.get("volume_ratio_50")),
            "Likviditet": _ai_candidate_liquidity_status_v1864u(snapshot, config),
            "Slår marked": item.get("beats_market") or item.get("market_relative_note") or "Benchmark mangler",
            "Slår sektor": item.get("beats_sector") or item.get("sector_relative_note") or "Sektordata mangler",
            "Sterke signaler": ", ".join(breakdown.get("strong_signals") or []) or "-",
            "Sperrer/varsler": ", ".join(flags) if flags else "-",
            "Datamangler": ", ".join(breakdown.get("missing") or []) if breakdown.get("missing") else "-",
            "Score": round(score_num, 2) if score_num else "",
            "Confidence": f"{confidence}%" if isinstance(confidence, int) else confidence,
            "Risiko": risk,
            "Anbefaling": action_label,
            "Varsel": alert,
            "Endring": change,
            "Forklaring": _ai_candidate_score_explanation_v1864m(score_num, f"{confidence}%" if isinstance(confidence, int) else confidence, str(risk), source_evidence_for_score, change, breakdown),
            "Neste handling": next_action,
        })
    rows.sort(key=lambda row: float(row.get("Score") or 0.0), reverse=True)
    for new_rank, row in enumerate(rows, start=1):
        ticker = normalize_user_ticker(row.get("Ticker"))
        row["Rank"] = new_rank
        row["Endring"] = _ai_candidate_change_label_v1864m(ticker, new_rank, float(row.get("Score") or 0.0), previous_map)
        explanation = str(row.get("Forklaring") or "")
        if " | endring " in explanation:
            explanation = explanation.split(" | endring ", 1)[0]
        row["Forklaring"] = f"{explanation} | endring {row['Endring']}" if explanation else f"endring {row['Endring']}"
    return rows


def _load_ai_candidate_latest_result_v1864m() -> dict:
    try:
        from services.storage_service import get_storage_service

        result = get_storage_service().read_json("analysis_snapshots/ai_candidate_test_latest.json", {}) or {}
        return dict(result) if isinstance(result, dict) else {}
    except Exception:
        return {}
