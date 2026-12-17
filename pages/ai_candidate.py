"""Streamlit controls and results for AI Kandidattest."""
from __future__ import annotations

from datetime import datetime
import html
import json

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from app_version import get_app_build_label
from banner_tools import normalize_user_ticker
from market_universe import production_market_scope_options
from ui_library.work_progress import job_bar

from candidate_evaluation import (
    AI_CANDIDATE_CORE_SIGNALS_V1864T,
    AI_CANDIDATE_CORE_SIGNAL_DEFAULT_LABELS_V1864T,
    AI_CANDIDATE_EVALUATION_DEFAULTS_V1864Q,
    AI_CANDIDATE_HORIZON_OPTIONS_V1864S,
    AI_CANDIDATE_LIVE_SIGNAL_LIMIT_V1864X,
    AI_CANDIDATE_MARKET_CLIMATE_MODES_V1865,
    AI_CANDIDATE_SOURCE_OPTIONS_V1864Q,
    AI_CANDIDATE_SOURCE_SUPPORT_MODES_V1864U,
    AI_CANDIDATE_SPECIAL_SEARCH_OPTIONS_V1864T,
    _ai_candidate_core_signal_keys_v1864t,
    _ai_candidate_core_signal_labels_v1864t,
    _ai_candidate_default_core_weights_v1864t,
    _ai_candidate_enrich_live_signals_v1864x,
    _ai_candidate_horizon_v1864s,
    _ai_candidate_load_evaluation_config_v1864q,
    _ai_candidate_market_climate_compact_v1865,
    _ai_candidate_market_climate_mode_v1865,
    _ai_candidate_previous_rank_map_v1864m,
    _ai_candidate_result_rows_v1864l,
    _ai_candidate_runtime_config_with_climate_v1865,
    _ai_candidate_save_evaluation_config_v1864q,
    _ai_candidate_search_label_v1864t,
    _ai_candidate_search_weight_label_v1864t,
    _ai_candidate_source_label_v1864q,
    _ai_candidate_source_list_v1864q,
    _ai_candidate_source_status_v1864l,
    _ai_candidate_source_support_mode_v1864u,
    _ai_candidate_source_tickers_multi_v1864q,
    _ai_candidate_special_search_v1864t,
    _ai_candidate_standard_config_v1864s,
    _load_ai_candidate_latest_result_v1864m,
)

from candidate_report import (
    _ai_candidate_basename_v1864l,
    _ai_candidate_chart_history_v1864u,
    _ai_candidate_csv_v1864l,
    _ai_candidate_detail_html_v1864t,
    _ai_candidate_detail_rows_v1864t,
    _ai_candidate_html_v1864l,
    _ai_candidate_json_v1864l,
)


def _render_ai_candidate_evaluation_setup_v1864q() -> dict:
    saved_config = _ai_candidate_load_evaluation_config_v1864q()
    key_prefix = "ai_candidate_eval_v1864q"
    if st.session_state.get(f"{key_prefix}_loaded") != saved_config:
        for key, value in saved_config.items():
            st.session_state[f"{key_prefix}_{key}"] = value
        st.session_state[f"{key_prefix}_loaded"] = dict(saved_config)

    def _state(key: str, default=None):
        return st.session_state.get(f"{key_prefix}_{key}", saved_config.get(key, default))

    def _num_state(key: str, default=0.0) -> float:
        try:
            return float(_state(key, default))
        except Exception:
            return float(default)

    def _int_state(key: str, default=0) -> int:
        try:
            return int(_state(key, default))
        except Exception:
            return int(default)

    with st.expander("Evalueringsoppsett", expanded=False):
        st.caption("Oppsettet styrer faktisk søk, score og rapport. Rene signalvalg teller rent; spesialsøk viser egen oppskrift.")
        h_col, n_col = st.columns([0.55, 1.45])
        with h_col:
            current_horizon = _ai_candidate_horizon_v1864s({"horizon": _state("horizon", saved_config.get("horizon"))})
            horizon = st.selectbox(
                "Tidshorisont",
                AI_CANDIDATE_HORIZON_OPTIONS_V1864S,
                index=AI_CANDIDATE_HORIZON_OPTIONS_V1864S.index(current_horizon),
                key=f"{key_prefix}_horizon",
                help="Dette valget endrer hvordan delsignalene tolkes. Profilnavn alene endrer ikke scoringen.",
            )
        with n_col:
            name = st.text_input("Profilnavn", key=f"{key_prefix}_profile_name")

        st.markdown("**1. Signalvalg**")
        special_index = AI_CANDIDATE_SPECIAL_SEARCH_OPTIONS_V1864T.index(
            _ai_candidate_special_search_v1864t({"special_search": _state("special_search", "Ingen")})
        )
        special_search = st.selectbox(
            "Spesialsøk",
            AI_CANDIDATE_SPECIAL_SEARCH_OPTIONS_V1864T,
            index=special_index,
            key=f"{key_prefix}_special_search",
            help="Velg Ingen for rent Momentum/Estimat/Eiertrykk-søk. Spesialsøk bruker egen ferdig oppskrift.",
        )

        saved_active_labels = _ai_candidate_core_signal_labels_v1864t(_state("active_core_signals", saved_config.get("active_core_signals")))
        selected_core_labels: list[str] = []
        if special_search == "Ingen":
            st.caption("Velg ett eller flere hovedsignaler. Når bare ett signal er valgt, teller bare dette signalet i søkescore.")
            sig_cols = st.columns(3)
            for sig_col, label in zip(sig_cols, AI_CANDIDATE_CORE_SIGNAL_DEFAULT_LABELS_V1864T):
                with sig_col:
                    if st.checkbox(
                        label,
                        value=label in saved_active_labels,
                        key=f"{key_prefix}_core_{AI_CANDIDATE_CORE_SIGNALS_V1864T[label]}",
                    ):
                        selected_core_labels.append(label)
            if not selected_core_labels:
                selected_core_labels = ["Momentum / relativ styrke"]
                st.info("Minst ett hovedsignal må være aktivt. Momentum brukes som trygg fallback.")
            selected_core_keys = _ai_candidate_core_signal_keys_v1864t(selected_core_labels)
            default_search_weights = _ai_candidate_default_core_weights_v1864t(selected_core_keys)
            sw1, sw2, sw3, sw4 = st.columns([1, 1, 1, 0.22])
            with sw1:
                search_momentum_weight = st.slider(
                    "Momentum-vekt",
                    0,
                    100,
                    _int_state("search_momentum_weight", default_search_weights.get("momentum", 0)),
                    1,
                    key=f"{key_prefix}_search_momentum_weight",
                    disabled=("momentum" not in selected_core_keys),
                )
            with sw2:
                search_estimate_weight = st.slider(
                    "Estimat-vekt",
                    0,
                    100,
                    _int_state("search_estimate_weight", default_search_weights.get("estimate", 0)),
                    1,
                    key=f"{key_prefix}_search_estimate_weight",
                    disabled=("estimate" not in selected_core_keys),
                )
            with sw3:
                search_insider_weight = st.slider(
                    "Eiertrykk-vekt",
                    0,
                    100,
                    _int_state("search_insider_weight", default_search_weights.get("insider", 0)),
                    1,
                    key=f"{key_prefix}_search_insider_weight",
                    disabled=("insider" not in selected_core_keys),
                )
            with sw4:
                if st.button("Std", key="ai_candidate_search_std_v1864t", help="Sett standard vekter for valgte signaler."):
                    for key, value in default_search_weights.items():
                        st.session_state[f"{key_prefix}_search_{key}_weight"] = int(value)
                    st.rerun()
            manual_total = sum([
                search_momentum_weight if "momentum" in selected_core_keys else 0,
                search_estimate_weight if "estimate" in selected_core_keys else 0,
                search_insider_weight if "insider" in selected_core_keys else 0,
            ])
            if manual_total != 100:
                st.info(f"Søkevektene summerer til {manual_total} %. Motoren normaliserer automatisk til 100 %.")
        else:
            selected_core_labels = saved_active_labels or ["Momentum / relativ styrke"]
            selected_core_keys = _ai_candidate_core_signal_keys_v1864t(selected_core_labels)
            default_search_weights = _ai_candidate_default_core_weights_v1864t(selected_core_keys)
            search_momentum_weight = _int_state("search_momentum_weight", default_search_weights.get("momentum", 0))
            search_estimate_weight = _int_state("search_estimate_weight", default_search_weights.get("estimate", 0))
            search_insider_weight = _int_state("search_insider_weight", default_search_weights.get("insider", 0))
            st.info(f"Spesialsøk aktivt: {_ai_candidate_search_weight_label_v1864t({'special_search': special_search})}. Hovedsignal-sliderne er ikke brukt i denne kjøringen.")

        st.markdown("**2. Kildestøtte**")
        support_mode = _ai_candidate_source_support_mode_v1864u({"source_support_mode": _state("source_support_mode", "Vis som info")})
        source_support_mode = st.selectbox(
            "Hvordan skal importerte kilder påvirke søket?",
            AI_CANDIDATE_SOURCE_SUPPORT_MODES_V1864U,
            index=AI_CANDIDATE_SOURCE_SUPPORT_MODES_V1864U.index(support_mode),
            key=f"{key_prefix}_source_support_mode",
            help="Ingen = ikke brukt i score. Vis som info = forklares i tabell/rapport. Bruk som støtte i score = ferske kilder kan løfte rangering.",
        )

        st.markdown("**3. Markedsklima**")
        climate_mode_current = _ai_candidate_market_climate_mode_v1865({"market_climate_mode": _state("market_climate_mode", "Bruk i score")})
        climate_cols = st.columns([0.34, 0.50, 0.16])
        with climate_cols[0]:
            market_climate_mode = st.selectbox(
                "Hvordan skal markedsklima brukes?",
                AI_CANDIDATE_MARKET_CLIMATE_MODES_V1865,
                index=AI_CANDIDATE_MARKET_CLIMATE_MODES_V1865.index(climate_mode_current),
                key=f"{key_prefix}_market_climate_mode",
                help="Av = ikke brukt. Vis som info = bare rapport. Bruk i score = klima kan løfte/trekke og cappe i svakt marked.",
            )
        with climate_cols[1]:
            climate_preview = _ai_candidate_market_climate_compact_v1865({"market_climate_mode": market_climate_mode})
            if climate_preview.get("available"):
                st.caption(f"{climate_preview.get('summary')} | {climate_preview.get('action') or ''}")
            else:
                st.caption("Ingen lagret Markedsklima-snapshot. Kjør Markedsklima først, eller la modusen stå på info/av.")
        with climate_cols[2]:
            if st.button("Std klima", key="ai_candidate_market_climate_std_v1866", help="Tilbakestill bare markedsklima-effekten til standard for valgt horisont."):
                standard_config = _ai_candidate_standard_config_v1864s(horizon)
                for climate_key in [
                    "market_climate_mode",
                    "market_climate_score_weight",
                    "market_climate_cap_enabled",
                    "market_climate_cap_threshold",
                    "market_climate_low_score_cap",
                    "market_climate_warn_missing",
                ]:
                    st.session_state[f"{key_prefix}_{climate_key}"] = standard_config.get(
                        climate_key,
                        AI_CANDIDATE_EVALUATION_DEFAULTS_V1864Q.get(climate_key),
                    )
                st.rerun()

        show_advanced = st.checkbox("Vis avansert scoring, kilder og sperrer", value=False, key=f"{key_prefix}_show_advanced_v1864u")

        relative_strength_weight = _int_state("relative_strength_weight", 25)
        estimate_revision_weight = _int_state("estimate_revision_weight", 25)
        insider_buy_weight = _int_state("insider_buy_weight", 20)
        growth_weight = _int_state("growth_weight", 15)
        technical_trend_weight = _int_state("technical_trend_weight", 15)
        market_weight = _num_state("market_score_weight", 1.10)
        finansavisen_bonus = _num_state("finansavisen_bonus", 0.20)
        nbim_bonus = _num_state("nbim_bonus", 0.15)
        folketrygdfondet_bonus = _num_state("folketrygdfondet_bonus", 0.15)
        multi_source_bonus = _num_state("multi_source_bonus", 0.15)
        medium_risk_penalty = _num_state("medium_risk_penalty", 0.15)
        high_risk_penalty = _num_state("high_risk_penalty", 0.45)
        strong_threshold = _num_state("strong_threshold", 7.40)
        consider_threshold = _num_state("consider_threshold", 6.30)
        wait_threshold = _num_state("wait_threshold", 5.20)
        source_full_bonus_days = _int_state("source_full_bonus_days", 45)
        source_partial_bonus_days = _int_state("source_partial_bonus_days", 120)
        source_partial_bonus_factor = _num_state("source_partial_bonus_factor", 0.35)
        old_source_penalty = _num_state("old_source_penalty", 0.20)
        exclude_old_sources_from_multi_bonus = bool(_state("exclude_old_sources_from_multi_bonus", True))
        require_above_200dma = bool(_state("require_above_200dma", True))
        warn_below_50dma = bool(_state("warn_below_50dma", True))
        hard_guard_score_cap = _num_state("hard_guard_score_cap", 6.10)
        warn_high_debt = bool(_state("warn_high_debt", True))
        max_debt_to_equity = _int_state("max_debt_to_equity", 150)
        hard_guard_penalty = _num_state("hard_guard_penalty", 0.50)
        warn_falling_growth = bool(_state("warn_falling_growth", True))
        warn_weak_liquidity = bool(_state("warn_weak_liquidity", True))
        min_avg_volume = _int_state("min_avg_volume", 50000)
        warn_stale_data = bool(_state("warn_stale_data", True))
        stale_data_days = _int_state("stale_data_days", 7)
        warn_single_signal = bool(_state("warn_single_signal", True))
        signal_positive_threshold = _num_state("signal_positive_threshold", 6.50)
        alert_threshold = _num_state("alert_threshold", 7.50)
        min_confidence_for_strong = _int_state("min_confidence_for_strong", 60)
        market_climate_score_weight = _num_state("market_climate_score_weight", 0.45)
        market_climate_cap_enabled = bool(_state("market_climate_cap_enabled", True))
        market_climate_cap_threshold = _int_state("market_climate_cap_threshold", 45)
        market_climate_low_score_cap = _num_state("market_climate_low_score_cap", 7.20)
        market_climate_warn_missing = bool(_state("market_climate_warn_missing", True))

        if show_advanced:
            st.markdown("**3. Signalprofil og scoring**")
            w1, w2, w3, w4, w5 = st.columns(5)
            with w1:
                relative_strength_weight = st.slider("Relativ styrke", 0, 50, relative_strength_weight, 1, key=f"{key_prefix}_relative_strength_weight")
            with w2:
                estimate_revision_weight = st.slider("Estimatendringer", 0, 50, estimate_revision_weight, 1, key=f"{key_prefix}_estimate_revision_weight")
            with w3:
                insider_buy_weight = st.slider("Insiderkjop", 0, 50, insider_buy_weight, 1, key=f"{key_prefix}_insider_buy_weight")
            with w4:
                growth_weight = st.slider("Omsetning/resultat", 0, 50, growth_weight, 1, key=f"{key_prefix}_growth_weight")
            with w5:
                technical_trend_weight = st.slider("Teknisk trend", 0, 50, technical_trend_weight, 1, key=f"{key_prefix}_technical_trend_weight")

            st.markdown("**4. Kildebonus og ferskhet**")
            c1, c2, c3 = st.columns(3)
            with c1:
                market_weight = st.slider("Marked scorevekt", 0.60, 1.40, float(market_weight), 0.05, key=f"{key_prefix}_market_score_weight")
                finansavisen_bonus = st.slider("Finansavisen kildebonus", 0.00, 1.00, float(finansavisen_bonus), 0.05, key=f"{key_prefix}_finansavisen_bonus")
                nbim_bonus = st.slider("Oljefond/NBIM kildebonus", 0.00, 1.00, float(nbim_bonus), 0.05, key=f"{key_prefix}_nbim_bonus")
            with c2:
                folketrygdfondet_bonus = st.slider("Folketrygdfondet kildebonus", 0.00, 1.00, float(folketrygdfondet_bonus), 0.05, key=f"{key_prefix}_folketrygdfondet_bonus")
                multi_source_bonus = st.slider("Bonus for flere ferske kilder", 0.00, 1.00, float(multi_source_bonus), 0.05, key=f"{key_prefix}_multi_source_bonus")
                source_partial_bonus_factor = st.slider("Redusert bonusfaktor", 0.00, 1.00, float(source_partial_bonus_factor), 0.05, key=f"{key_prefix}_source_partial_bonus_factor")
            with c3:
                source_full_bonus_days = st.number_input("Full kildebonus t.o.m. dager", min_value=1, max_value=365, value=int(source_full_bonus_days), step=1, key=f"{key_prefix}_source_full_bonus_days")
                source_partial_bonus_days = st.number_input("Redusert bonus t.o.m. dager", min_value=1, max_value=730, value=int(source_partial_bonus_days), step=5, key=f"{key_prefix}_source_partial_bonus_days")
                old_source_penalty = st.slider("Trekk ved gammel/ukjent kilde", 0.00, 1.00, float(old_source_penalty), 0.05, key=f"{key_prefix}_old_source_penalty")
                exclude_old_sources_from_multi_bonus = st.checkbox("Flere-kilder bonus krever ferske kilder", value=bool(exclude_old_sources_from_multi_bonus), key=f"{key_prefix}_exclude_old_sources_from_multi_bonus")

            st.markdown("**5. Markedsklima-effekt**")
            mc1, mc2, mc3, mc4 = st.columns(4)
            with mc1:
                market_climate_score_weight = st.slider("Maks klimaeffekt", 0.00, 1.50, float(market_climate_score_weight), 0.05, key=f"{key_prefix}_market_climate_score_weight")
            with mc2:
                market_climate_cap_enabled = st.checkbox("Cap score ved svakt klima", value=bool(market_climate_cap_enabled), key=f"{key_prefix}_market_climate_cap_enabled")
            with mc3:
                market_climate_cap_threshold = st.slider("Svakt klima under score", 0, 70, int(market_climate_cap_threshold), 1, key=f"{key_prefix}_market_climate_cap_threshold")
            with mc4:
                market_climate_low_score_cap = st.slider("Maks kandidat-score i svakt klima", 4.00, 9.00, float(market_climate_low_score_cap), 0.05, key=f"{key_prefix}_market_climate_low_score_cap")
                market_climate_warn_missing = st.checkbox("Varsle manglende klima", value=bool(market_climate_warn_missing), key=f"{key_prefix}_market_climate_warn_missing")

            st.markdown("**6. Risiko, sperrer og terskler**")
            g1, g2, g3, g4 = st.columns(4)
            with g1:
                require_above_200dma = st.checkbox("Krev/marker 200-dagers trend", value=bool(require_above_200dma), key=f"{key_prefix}_require_above_200dma")
                warn_below_50dma = st.checkbox("Varsle under 50-dagers snitt", value=bool(warn_below_50dma), key=f"{key_prefix}_warn_below_50dma")
                hard_guard_score_cap = st.slider("Maks score ved hard sperre", 4.00, 7.50, float(hard_guard_score_cap), 0.05, key=f"{key_prefix}_hard_guard_score_cap")
            with g2:
                warn_high_debt = st.checkbox("Varsle høy gjeld", value=bool(warn_high_debt), key=f"{key_prefix}_warn_high_debt")
                max_debt_to_equity = st.number_input("Maks debt/equity", min_value=0, max_value=500, value=int(max_debt_to_equity), step=5, key=f"{key_prefix}_max_debt_to_equity")
                hard_guard_penalty = st.slider("Trekk per hardt varsel", 0.00, 2.00, float(hard_guard_penalty), 0.05, key=f"{key_prefix}_hard_guard_penalty")
            with g3:
                warn_falling_growth = st.checkbox("Varsle fallende vekst", value=bool(warn_falling_growth), key=f"{key_prefix}_warn_falling_growth")
                warn_weak_liquidity = st.checkbox("Varsle svak likviditet", value=bool(warn_weak_liquidity), key=f"{key_prefix}_warn_weak_liquidity")
                min_avg_volume = st.number_input("Min snittvolum 20d", min_value=0, max_value=5000000, value=int(min_avg_volume), step=5000, key=f"{key_prefix}_min_avg_volume")
            with g4:
                warn_stale_data = st.checkbox("Varsle gammel kursdata", value=bool(warn_stale_data), key=f"{key_prefix}_warn_stale_data")
                stale_data_days = st.number_input("Gammel kursdata etter dager", min_value=1, max_value=60, value=int(stale_data_days), step=1, key=f"{key_prefix}_stale_data_days")
                warn_single_signal = st.checkbox("Varsle ett svakt signalgrunnlag", value=bool(warn_single_signal), key=f"{key_prefix}_warn_single_signal")
                signal_positive_threshold = st.slider("Terskel sterkt delsignal", 5.00, 9.50, float(signal_positive_threshold), 0.05, key=f"{key_prefix}_signal_positive_threshold")

            t1, t2, t3, t4 = st.columns(4)
            with t1:
                medium_risk_penalty = st.slider("Trekk for middels risiko", 0.00, 1.00, float(medium_risk_penalty), 0.05, key=f"{key_prefix}_medium_risk_penalty")
            with t2:
                high_risk_penalty = st.slider("Trekk for høy risiko", 0.00, 1.50, float(high_risk_penalty), 0.05, key=f"{key_prefix}_high_risk_penalty")
            with t3:
                strong_threshold = st.slider("Terskel Sterk kandidat", 5.00, 9.50, float(strong_threshold), 0.05, key=f"{key_prefix}_strong_threshold")
                consider_threshold = st.slider("Terskel Vurder", 4.00, 8.50, float(consider_threshold), 0.05, key=f"{key_prefix}_consider_threshold")
            with t4:
                wait_threshold = st.slider("Terskel Vent", 3.00, 7.50, float(wait_threshold), 0.05, key=f"{key_prefix}_wait_threshold")
                alert_threshold = st.slider("Varselterskel score", 5.00, 9.80, float(alert_threshold), 0.05, key=f"{key_prefix}_alert_threshold")
                min_confidence_for_strong = st.slider("Min confidence for Sterk kandidat", 30, 95, int(min_confidence_for_strong), 1, key=f"{key_prefix}_min_confidence_for_strong")
        else:
            st.caption("Avansert scoring er skjult. Lagrede verdier brukes fortsatt i rapport og JSON.")

        current_config = {
            "profile_name": name or f"Standard {horizon}",
            "horizon": horizon,
            "relative_strength_weight": relative_strength_weight,
            "estimate_revision_weight": estimate_revision_weight,
            "insider_buy_weight": insider_buy_weight,
            "growth_weight": growth_weight,
            "technical_trend_weight": technical_trend_weight,
            "market_score_weight": market_weight,
            "finansavisen_bonus": finansavisen_bonus,
            "nbim_bonus": nbim_bonus,
            "folketrygdfondet_bonus": folketrygdfondet_bonus,
            "multi_source_bonus": multi_source_bonus,
            "medium_risk_penalty": medium_risk_penalty,
            "high_risk_penalty": high_risk_penalty,
            "hard_guard_score_cap": hard_guard_score_cap,
            "hard_guard_penalty": hard_guard_penalty,
            "strong_threshold": strong_threshold,
            "consider_threshold": consider_threshold,
            "wait_threshold": wait_threshold,
            "alert_threshold": alert_threshold,
            "min_confidence_for_strong": min_confidence_for_strong,
            "require_above_200dma": bool(require_above_200dma),
            "warn_below_50dma": bool(warn_below_50dma),
            "warn_high_debt": bool(warn_high_debt),
            "max_debt_to_equity": int(max_debt_to_equity),
            "warn_falling_growth": bool(warn_falling_growth),
            "warn_weak_liquidity": bool(warn_weak_liquidity),
            "min_avg_volume": int(min_avg_volume),
            "warn_stale_data": bool(warn_stale_data),
            "stale_data_days": int(stale_data_days),
            "warn_single_signal": bool(warn_single_signal),
            "signal_positive_threshold": signal_positive_threshold,
            "source_full_bonus_days": int(source_full_bonus_days),
            "source_partial_bonus_days": int(source_partial_bonus_days),
            "source_partial_bonus_factor": float(source_partial_bonus_factor),
            "old_source_penalty": float(old_source_penalty),
            "exclude_old_sources_from_multi_bonus": bool(exclude_old_sources_from_multi_bonus),
            "source_support_mode": source_support_mode,
            "market_climate_mode": market_climate_mode,
            "market_climate_score_weight": float(market_climate_score_weight),
            "market_climate_cap_enabled": bool(market_climate_cap_enabled),
            "market_climate_cap_threshold": int(market_climate_cap_threshold),
            "market_climate_low_score_cap": float(market_climate_low_score_cap),
            "market_climate_warn_missing": bool(market_climate_warn_missing),
            "active_core_signals": list(selected_core_labels),
            "special_search": special_search,
            "search_momentum_weight": int(search_momentum_weight),
            "search_estimate_weight": int(search_estimate_weight),
            "search_insider_weight": int(search_insider_weight),
        }
        total_weight = relative_strength_weight + estimate_revision_weight + insider_buy_weight + growth_weight + technical_trend_weight
        if show_advanced and total_weight != 100:
            st.info(f"Signalprofilvektene summerer til {total_weight} %. Motoren normaliserer automatisk til 100 %.")

        b1, b2, b3 = st.columns([0.22, 0.22, 0.56])
        with b1:
            if st.button("Lagre oppsett", key="ai_candidate_save_eval_setup_v1864q"):
                _ai_candidate_save_evaluation_config_v1864q(current_config)
                st.success("Evalueringsoppsett lagret.")
        with b2:
            if st.button("Standard", key="ai_candidate_reset_eval_setup_v1864q", help="Bruk standard for valgt horisont."):
                standard_config = _ai_candidate_standard_config_v1864s(horizon)
                _ai_candidate_save_evaluation_config_v1864q(standard_config)
                for key, value in standard_config.items():
                    st.session_state[f"{key_prefix}_{key}"] = value
                st.session_state[f"{key_prefix}_loaded"] = dict(standard_config)
                st.rerun()
        with b3:
            st.caption("Standardene prioriterer fersk markedsdata. Kildestøtte bestemmer om importerte data bare forklarer eller også påvirker score.")
    return current_config


def _save_ai_candidate_result_v1864l(result: dict) -> None:
    st.session_state["ai_candidate_test_last_result_v1864l"] = result
    try:
        from services.storage_service import get_storage_service

        storage = get_storage_service()
        storage.write_json("analysis_snapshots/ai_candidate_test_latest.json", result)
        storage.append_jsonl("analysis_snapshots/ai_candidate_test_runs.jsonl", {
            "created_at": result.get("created_at"),
            "source": result.get("source"),
            "market": result.get("market"),
            "candidate_count": len(result.get("rows") or []),
        })
    except Exception:
        pass


def _ai_candidate_selected_rows_from_editor_v1864m(edited_rows) -> list[dict]:
    try:
        records = pd.DataFrame(edited_rows).to_dict("records")
    except Exception:
        records = list(edited_rows or []) if isinstance(edited_rows, list) else []
    selected: list[dict] = []
    for row in records:
        if isinstance(row, dict) and bool(row.get("Velg")):
            clean = {key: value for key, value in row.items() if key != "Velg"}
            selected.append(clean)
    return selected


def _ai_candidate_pipeline_rows_v1864m(rows: list[dict]) -> list[dict]:
    out: list[dict] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        ticker = normalize_user_ticker(row.get("Ticker") or row.get("ticker"))
        if not ticker:
            continue
        out.append({
            "ticker": ticker,
            "name": row.get("Navn") or row.get("name") or ticker,
            "market": row.get("Marked") or row.get("market") or "",
            "country": row.get("Land") or row.get("country") or "",
            "exchange": row.get("Bors") or row.get("exchange") or "",
            "score": row.get("Score") or row.get("score") or 0,
            "confidence": row.get("Confidence") or row.get("confidence") or "",
            "risk": row.get("Risiko") or row.get("risk") or "",
            "recommended_action": row.get("Anbefaling") or row.get("recommended_action") or "",
            "reason": row.get("Forklaring") or row.get("Hvorfor med") or "",
            "source": "AI Kandidattest",
            "source_strength": row.get("Kildestyrke") or "",
            "source_evidence": row.get("Kilder") or "",
            "change_label": row.get("Endring") or "",
        })
    return out


def _ai_candidate_open_stage_v1864m(
    stage_id: str, rows: list[dict], *, pipeline_service, open_stage,
) -> None:
    pipeline_rows = _ai_candidate_pipeline_rows_v1864m(rows)
    if not pipeline_rows:
        st.warning("Velg minst en kandidat først.")
        return
    try:
        pipeline = pipeline_service()
        pipeline.save_stage_input(
            stage_id,
            pipeline_rows,
            origin_stage_id="ai_candidate_test",
            source_label="AI Kandidattest",
            context={"from_ai_candidate_test": True, "manual_selection": True},
            max_items=len(pipeline_rows),
        )
    except Exception as exc:
        st.warning(f"Kunne ikke sende kandidatene videre: {exc}")
        return
    open_stage(stage_id)


def _ai_candidate_send_watchlist_v1864m(rows: list[dict]) -> None:
    tickers = [normalize_user_ticker(row.get("Ticker") or row.get("ticker")) for row in rows or []]
    tickers = [ticker for ticker in tickers if ticker]
    if not tickers:
        st.warning("Velg minst en kandidat først.")
        return
    existing = [normalize_user_ticker(ticker) for ticker in (st.session_state.get("latest_watchlist_tickers_v156") or [])]
    merged = list(dict.fromkeys([ticker for ticker in existing + tickers if ticker]))
    st.session_state["latest_watchlist_tickers_v156"] = merged
    st.session_state["watchlist"] = merged
    st.success(f"La {len(tickers)} valgte kandidater i watchlist.")


def _render_ai_candidate_technical_chart_v1864u(ticker: str) -> None:
    hist, err = _ai_candidate_chart_history_v1864u(ticker)
    if hist is None or hist.empty:
        st.caption(f"Teknisk kurve kunne ikke hentes: {err}")
        return
    close = hist["Close"].dropna()
    if close.empty:
        st.caption("Teknisk kurve mangler sluttkurs.")
        return
    ma50 = close.rolling(50).mean()
    ma200 = close.rolling(200).mean()
    high_52w = float(close.tail(min(252, len(close))).max())
    last_close = float(close.iloc[-1])
    st.caption(
        f"Siste kurs: {last_close:.2f} | 52-ukers høyde: {high_52w:.2f} | "
        f"Avstand til 52u høy: {(last_close / high_52w * 100.0) if high_52w else 0.0:.1f}%"
    )
    st.markdown(f"**{ticker} kurs, MA50/MA200 og 52-ukers høyde**")
    st.caption("Linjer: Kurs, MA50, MA200, 52u høyde og siste kurs. Legend holdes utenfor grafen for å unngå overlapp.")
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=close.index, y=close, name="Kurs", mode="lines", line=dict(color="#0f7ae5", width=2.0)))
    fig.add_trace(go.Scatter(x=ma50.index, y=ma50, name="MA50", mode="lines", line=dict(color="#60a5fa", width=1.6)))
    fig.add_trace(go.Scatter(x=ma200.index, y=ma200, name="MA200", mode="lines", line=dict(color="#ef4444", width=1.6)))
    fig.add_trace(go.Scatter(
        x=[close.index[0], close.index[-1]],
        y=[high_52w, high_52w],
        name=f"52u høy {high_52w:.2f}",
        mode="lines",
        line=dict(color="#111827", width=1.6, dash="dot"),
        hoverinfo="skip",
    ))
    fig.add_trace(go.Scatter(
        x=[close.index[0], close.index[-1]],
        y=[last_close, last_close],
        name=f"Siste {last_close:.2f}",
        mode="lines",
        line=dict(color="#10b981", width=1.6, dash="dash"),
        hoverinfo="skip",
    ))
    fig.update_layout(
        height=330,
        margin=dict(l=10, r=10, t=12, b=24),
        title_text="",
        xaxis_title="",
        yaxis_title="",
        showlegend=False,
    )
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False, "responsive": True})
    if "Volume" in hist:
        volume = hist["Volume"].dropna()
        if not volume.empty:
            vol20 = volume.rolling(20).mean()
            vol50 = volume.rolling(50).mean()
            vfig = go.Figure()
            st.markdown(f"**{ticker} volum mot 20/50-dagers snitt**")
            st.caption("Volum: stolper med 20- og 50-dagers snitt som egne linjer.")
            vfig.add_trace(go.Bar(x=volume.index, y=volume, name="Volum", marker_color="#0f7ae5"))
            vfig.add_trace(go.Scatter(x=vol20.index, y=vol20, name="Volum 20d", mode="lines", line=dict(color="#60a5fa", width=1.5)))
            vfig.add_trace(go.Scatter(x=vol50.index, y=vol50, name="Volum 50d", mode="lines", line=dict(color="#ef4444", width=1.5)))
            vfig.update_layout(
                height=240,
                margin=dict(l=10, r=10, t=12, b=24),
                title_text="",
                xaxis_title="",
                yaxis_title="",
                showlegend=False,
            )
            st.plotly_chart(vfig, width="stretch", config={"displayModeBar": False, "responsive": True})


def _render_ai_candidate_climate_banner_v1866(result: dict | None) -> None:
    climate = (result or {}).get("market_climate") if isinstance(result, dict) else {}
    if not isinstance(climate, dict) or not climate:
        return
    level = climate.get("climate_level") if isinstance(climate.get("climate_level"), dict) else {}
    color = str(level.get("Farge") or "#64748b")
    level_text = str(level.get("Nivå") or climate.get("label") or "-")
    code = str(level.get("Fargekode") or "-")
    mode = html.escape(str(climate.get("mode") or "-"))
    summary = html.escape(str(climate.get("summary") or "-"))
    action = html.escape(str(climate.get("action") or "-"))
    effect = html.escape(str(climate.get("effect_text") or "Se radene"))
    impact = html.escape(str(climate.get("impact_text") or level.get("Tolkning") or ""))
    st.markdown(
        f"""
        <div style="border:1px solid rgba(148,163,184,.35);border-left:8px solid {color};border-radius:10px;padding:.7rem .85rem;margin:.35rem 0 .7rem 0;background:rgba(15,23,42,.36);">
          <div style="display:flex;gap:.5rem;align-items:center;flex-wrap:wrap;">
            <span style="border-radius:999px;background:{color};color:#fff;font-weight:950;padding:.2rem .62rem;">{html.escape(code)}: {html.escape(level_text)}</span>
            <b>Markedsklima ved kjøring</b>
            <span style="color:#cbd5e1;">Modus: {mode}</span>
          </div>
          <div style="color:#e5e7eb;margin-top:.25rem;">{summary}</div>
          <div style="color:#cbd5e1;margin-top:.18rem;">Effekt: {effect}. {impact}</div>
          <div style="color:#cbd5e1;margin-top:.18rem;">{action}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _render_ai_candidate_selection_v1864m(
    rows: list[dict], result: dict | None = None, *, pipeline_service, open_stage,
) -> list[dict]:
    st.markdown("#### Velg kandidater")
    st.caption("Kryss av radene du vil sende videre. Kandidatene kan rutes direkte til resten av appen uten å kjøre ny test.")
    _render_ai_candidate_climate_banner_v1866(result)
    display_rows = []
    for row in rows or []:
        display_rows.append({"Velg": False, **dict(row)})
    display_df = pd.DataFrame(display_rows)
    edited = st.data_editor(
        display_df,
        width="stretch",
        hide_index=True,
        key="ai_candidate_selection_editor_v1864m",
        disabled=[col for col in display_df.columns if col != "Velg"],
        column_config={
            "Velg": st.column_config.CheckboxColumn("Velg", help="Velg kandidat for sending videre.", default=False),
        },
    )
    selected = _ai_candidate_selected_rows_from_editor_v1864m(edited)
    st.caption(f"Valgt: {len(selected)} av {len(rows or [])} kandidater.")
    c1, c2, c3, c4 = st.columns(4)
    with c1:
        if st.button("Top Picks", key="ai_candidate_send_top_picks_v1864m", disabled=not selected):
            _ai_candidate_open_stage_v1864m("top_picks", selected, pipeline_service=pipeline_service, open_stage=open_stage)
    with c2:
        if st.button("Beslutning", key="ai_candidate_send_decision_v1864m", disabled=not selected):
            _ai_candidate_open_stage_v1864m("decision_support", selected, pipeline_service=pipeline_service, open_stage=open_stage)
    with c3:
        if st.button("Paper", key="ai_candidate_send_paper_v1864m", disabled=not selected):
            _ai_candidate_open_stage_v1864m("paper_trading", selected, pipeline_service=pipeline_service, open_stage=open_stage)
    with c4:
        if st.button("Watchlist", key="ai_candidate_send_watchlist_v1864m", disabled=not selected):
            _ai_candidate_send_watchlist_v1864m(selected)
    detail_options = ["Velg ticker"] + [str(row.get("Ticker") or "") for row in rows or [] if row.get("Ticker")]
    detail_choice = st.selectbox("Detaljvisning for enkel ticker", detail_options, key="ai_candidate_detail_ticker_v1864t")
    detail_rows = selected
    if detail_choice != "Velg ticker":
        detail_rows = [row for row in rows or [] if str(row.get("Ticker") or "") == detail_choice]
    if detail_rows:
        with st.expander("Detaljrapport", expanded=bool(selected) or detail_choice != "Velg ticker"):
            details = _ai_candidate_detail_rows_v1864t(detail_rows, result or {})
            st.dataframe(pd.DataFrame(details), width="stretch", hide_index=True)
            if detail_choice != "Velg ticker":
                st.markdown("##### Teknisk kurve")
                _render_ai_candidate_technical_chart_v1864u(detail_choice)
            base = _ai_candidate_basename_v1864l(result or {})
            d1, d2, d3 = st.columns(3)
            with d1:
                st.download_button(
                    "Detalj CSV",
                    data=pd.DataFrame(details).to_csv(index=False).encode("utf-8-sig"),
                    file_name=f"{base}_detalj.csv",
                    mime="text/csv",
                )
            with d2:
                st.download_button(
                    "Detalj Print/PDF HTML",
                    data=_ai_candidate_detail_html_v1864t(detail_rows, result or {}),
                    file_name=f"{base}_detaljrapport.html",
                    mime="text/html",
                )
            with d3:
                st.download_button(
                    "Detalj JSON",
                    data=json.dumps({"result": result or {}, "details": details}, ensure_ascii=False, indent=2, default=str).encode("utf-8"),
                    file_name=f"{base}_detalj.json",
                    mime="application/json",
                )
    return selected


def render_ai_candidate_test(
    *, render_sources, rank_market, decide_candidate, pipeline_service, open_stage,
) -> None:
    st.subheader("AI Kandidattest")
    st.caption("Samlet test for fersk kandidatfangst, importert kildeevidens, score, confidence, anbefaling og eksport.")
    with st.expander("Kilder og import", expanded=True):
        render_sources([])

    if "ai_candidate_sources_v1864q" not in st.session_state:
        st.session_state["ai_candidate_sources_v1864q"] = _ai_candidate_source_list_v1864q(
            st.session_state.get("ai_candidate_source_v1864l") or "Marked"
        )
    st.markdown("**Kilder til AI Kandidattest**")
    st.caption("Velg en eller flere kilder. Avhukingene er faste og lukker ingen stor nedtrekksboks.")
    current_sources = set(_ai_candidate_source_list_v1864q(st.session_state.get("ai_candidate_sources_v1864q") or ["Marked"]))
    selected_sources = []
    source_cols = st.columns(len(AI_CANDIDATE_SOURCE_OPTIONS_V1864Q))
    for col, source_option in zip(source_cols, AI_CANDIDATE_SOURCE_OPTIONS_V1864Q):
        with col:
            checked = st.checkbox(
                source_option,
                value=source_option in current_sources,
                key=f"ai_candidate_source_toggle_v1864s_{source_option.lower().replace('/', '_').replace(' ', '_')}",
            )
            if checked:
                selected_sources.append(source_option)
    st.session_state["ai_candidate_sources_v1864q"] = selected_sources
    source = _ai_candidate_source_label_v1864q(selected_sources) if selected_sources else "Ingen kilder valgt"

    c1, c2, c3, c4 = st.columns([0.9, 0.55, 1.2, 0.9])
    with c1:
        market = st.selectbox("Marked", production_market_scope_options(include_aggregate=True), index=0, key="ai_candidate_market_v1864l")
    with c2:
        limit = st.slider("Maks resultater", 5, 100, 30, 1, key="ai_candidate_limit_v1864l")
    with c3:
        manual_text = st.text_input("Manuell liste", key="ai_candidate_manual_v1864l", placeholder="EQNR.OL, NVDA, VOLV-B.ST")
    with c4:
        single_ticker_text = st.text_input("Enkel ticker", key="ai_candidate_single_ticker_v1864t", placeholder="AAPL eller KIT.OL")

    evaluation_config = _render_ai_candidate_evaluation_setup_v1864q()
    runtime_evaluation_config = _ai_candidate_runtime_config_with_climate_v1865(evaluation_config)

    source_status = _ai_candidate_source_status_v1864l(evaluation_config)
    with st.expander("Datakildestatus / ferskhet", expanded=False):
        st.dataframe(pd.DataFrame(source_status), width="stretch", hide_index=True)

    with st.expander("Hvordan evalueringen skjer", expanded=False):
        horizon = evaluation_config.get("horizon") or "1-6 mnd"
        st.markdown(
            f"- Signalprofil {horizon} bruker Relativ styrke, Estimatendringer, Insiderkjop, Omsetning/resultat og Teknisk trend som egne delsignaler.\n"
            f"- Aktiv signalmodus: {_ai_candidate_search_label_v1864t(evaluation_config)} ({_ai_candidate_search_weight_label_v1864t(evaluation_config)}).\n"
            "- I hard signalmodus teller bare valgte hovedsignaler eller valgt spesialsøk i selve søkescore.\n"
            f"- Ferske AI-signaler hentes for inntil {AI_CANDIDATE_LIVE_SIGNAL_LIMIT_V1864X} grovkandidater når FINNHUB_API_KEY eller FMP_API_KEY finnes: analytikerkonsensus, estimater/price target, resultat/earnings og insider.\n"
            f"- Kildestøtte: {_ai_candidate_source_support_mode_v1864u(evaluation_config)}.\n"
            "- Teknisk bevis viser 52-ukers høyde, MA50/MA200, volum mot 20/50-dagers snitt og likviditet når kursdata finnes.\n"
            "- Tidshorisont endrer faktisk vekting i motoren. Profilnavn er bare en etikett i rapporten.\n"
            "- Estimat-, insider- og vekstdata som mangler blir vist som Datamangler i resultatet, ikke skjult.\n"
            "- Sperrer og varsler kan cappe eller trekke ned score ved under 200-dagers snitt, høy gjeld, fallende vekst, svak likviditet, gammel kursdata eller for smalt signalgrunnlag."
        )
        st.markdown(
            "- Marked gir grunnscore fra fersk rangering.\n"
            "- Valgte importkilder gir bare full bonus når de faktisk har evidens på tickeren og kildedatoen er fersk nok.\n"
            "- Eldre eller udaterte institusjonsdata vises som historisk støtte og tas ut av flere-kilder bonus.\n"
            "- Risiko trekker ned før anbefaling settes.\n"
            "- Tersklene i Evalueringsoppsett styrer Sterk kandidat, Vurder, Vent og Varsel."
        )
        st.dataframe(
            pd.DataFrame([{"Parameter": key, "Verdi": value} for key, value in evaluation_config.items()]),
            width="stretch",
            hide_index=True,
        )

    single_ticker = normalize_user_ticker(single_ticker_text)
    scan_limit = 1 if single_ticker else min(250, max(int(limit) * 4, 60))
    preview_tickers = [single_ticker] if single_ticker else (_ai_candidate_source_tickers_multi_v1864q(selected_sources, market, int(scan_limit), manual_text) if selected_sources else [])
    if preview_tickers:
        st.caption(f"Input: {len(preview_tickers)} tickere. Eksempel: {', '.join(preview_tickers[:10])}")
    else:
        st.warning("Ingen kandidater funnet for valgt kilde. Importer datakilde, velg marked eller skriv manuell liste.")

    if st.button("Kjør test", key="ai_candidate_run_v1864l", type="primary", disabled=not bool(preview_tickers)):
        progress = job_bar(st, text="Starter AI Kandidattest")
        progress.progress(25, text="Henter ferske kurs-/scoredatasett")
        ranked = rank_market(
            f"AIKandidat_{source}_{market}_{evaluation_config.get('horizon')}",
            preview_tickers,
            max_count=len(preview_tickers),
            use_news=False,
            force_manual_fetch=True,
            include_insider=True,
        )
        progress.progress(55, text="Henter ferske estimat-/insider-/resultatsignaler")
        ranked, live_signal_summary = _ai_candidate_enrich_live_signals_v1864x(
            list(ranked or []),
            evaluation_config,
            result_limit=int(limit),
        )
        progress.progress(70, text="Kobler importert kildeevidens")
        previous_map = _ai_candidate_previous_rank_map_v1864m()
        rows = _ai_candidate_result_rows_v1864l(
            list(ranked or []),
            source=source,
            market=market,
            decide_candidate=decide_candidate,
            previous_map=previous_map,
            selected_sources=selected_sources,
            evaluation_config=runtime_evaluation_config,
        )[: int(limit)]
        result = {
            "version": get_app_build_label(),
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "source": source,
            "sources": _ai_candidate_source_list_v1864q(selected_sources),
            "market": market,
            "input_tickers": preview_tickers,
            "scan_limit": scan_limit,
            "result_limit": int(limit),
            "source_status": source_status,
            "live_signal_enrichment": live_signal_summary,
            "evaluation_config": evaluation_config,
            "market_climate": _ai_candidate_market_climate_compact_v1865(runtime_evaluation_config),
            "rows": rows,
        }
        _save_ai_candidate_result_v1864l(result)
        progress.progress(100, text=f"Ferdig: {len(rows)} kandidater")
        st.success(f"AI Kandidattest ferdig: {len(rows)} kandidater.")

    result = st.session_state.get("ai_candidate_test_last_result_v1864l") or _load_ai_candidate_latest_result_v1864m()
    rows = result.get("rows") if isinstance(result, dict) else []
    if isinstance(result, dict) and result.get("created_at"):
        if "ai_candidate_test_last_result_v1864l" not in st.session_state:
            st.caption("Viser sist lagrede AI Kandidattest. Kjør testen på nytt for fersk kandidatfangst.")
        st.markdown("#### Resultat")
        result_sources = ", ".join(_ai_candidate_source_list_v1864q(result.get("sources") or result.get("source")))
        result_eval = result.get("evaluation_config") if isinstance(result.get("evaluation_config"), dict) else {}
        result_profile = result_eval.get("profile_name") or "Standard"
        result_horizon = result_eval.get("horizon") or "1-6 mnd"
        live_summary = result.get("live_signal_enrichment") if isinstance(result.get("live_signal_enrichment"), dict) else {}
        st.caption(
            f"Kilder brukt i kjøringen: {result_sources or '-'} | Tidshorisont: {result_horizon} | "
            f"Signalmodus: {_ai_candidate_search_label_v1864t(result_eval)} | Evalueringsprofil: {result_profile}"
        )
        if live_summary:
            st.caption(
                f"Ferske AI-signaler: {live_summary.get('status')}; hentet "
                f"{live_summary.get('fetched', 0)} av {live_summary.get('rows', 0)} grovkandidater; "
                f"treff {live_summary.get('rows_with_signal_source', 0)}."
            )
        if rows:
            country_counts = pd.Series([row.get("Land") or "Ukjent" for row in rows]).value_counts().to_dict()
            source_counts = pd.Series([row.get("Kildestyrke") or "Marked" for row in rows]).value_counts().to_dict()
            st.caption(
                "Land: "
                + ", ".join(f"{key}: {value}" for key, value in country_counts.items())
                + " | Kildestyrke: "
                + ", ".join(f"{key}: {value}" for key, value in source_counts.items())
            )
            _render_ai_candidate_selection_v1864m(
                rows, result, pipeline_service=pipeline_service, open_stage=open_stage,
            )
        else:
            st.info("Kjøringen er lagret, men ga 0 kandidater. Eksporten under dokumenterer input, kildevalg og tomt resultat.")
        basename = _ai_candidate_basename_v1864l(result)
        st.markdown("#### Lagre / print / eksport")
        st.caption("HTML-filen er printvennlig og kan lagres som PDF fra nettleserens utskriftsdialog.")
        d1, d2, d3 = st.columns(3)
        with d1:
            st.download_button("CSV", data=_ai_candidate_csv_v1864l(result), file_name=f"{basename}.csv", mime="text/csv", width="stretch")
        with d2:
            st.download_button("Print/PDF HTML", data=_ai_candidate_html_v1864l(result), file_name=f"{basename}_rapport.html", mime="text/html", width="stretch")
        with d3:
            st.download_button("JSON snapshot", data=_ai_candidate_json_v1864l(result), file_name=f"{basename}.json", mime="application/json", width="stretch")
    else:
        st.info("Kjør testen for å lage et lagret analyseresultat med score, confidence, anbefaling og eksport.")
