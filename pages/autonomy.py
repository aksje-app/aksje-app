"""Renderer module extracted from app.py in v19.2.0.

Business calculations remain in the established services; this module owns only
the Streamlit presentation workflow and uses a compatibility context during the
transition away from the legacy monolith.
"""
from __future__ import annotations
from ui.legacy_context import bind_legacy_context

_PRESERVE = {'render_autonomy_core_control_center_v1880'}

def render_autonomy_core_control_center_v1880(_legacy_context) -> None:
    """Single, lazy workspace for all Autonomy operations."""
    bind_legacy_context(globals(), _legacy_context, preserve=_PRESERVE)
    from ui_library.components import hero_status
    from ui_library.shell import use_v2_shell
    from ui_library.theme import inject_design_system

    modern = use_v2_shell()
    inject_design_system(st, module="autonomy")
    if not modern:
        hero_status(st, title="Autonomi", body="Siste syklus, neste hendelse og beslutningsgrunnlag.", module="autonomy")
    requested = st.session_state.get("autonomy_core_workspace_slug_v1882") or st.session_state.get(
        "autonomy_core_workspace_active_slug_v19220_rc7", "overview",
    )
    autonomy_tools = requested in {"overview", "strategy_lab", "strategy_versions", "engine_details", "architecture"}
    if not modern or autonomy_tools or requested in {"autonomous_portfolio", "learning_portfolio"}:
        st.markdown("## 🧠 Autonomi")
    if not modern and st.button("📊 Forskningsfunn – se foreløpige resultater", key="open_interim_research_findings", width="stretch"):
        st.session_state["show_interim_research_findings"] = not st.session_state.get("show_interim_research_findings", False)
    if st.session_state.get("show_interim_research_findings", False):
        from research_findings_dashboard import render as render_research_findings
        render_research_findings(st)
    if not modern or requested in {"strategy_lab", "strategy_versions"}:
        with st.expander("Historisk testfremdrift", expanded=False):
            from strategy_history_progress_view import render as render_history_progress
            render_history_progress(st)
    if not modern or requested == "overview":
        # Visible independently of simple/expert mode and workspace selection.
        # This only reads the existing theoretical autonomy portfolio.
        try:
            from durable_runtime import read_json as _read_autonomy_json
            from storage_architecture import runtime_data_path as _autonomy_data_path
            from services.restart_ui_snapshot import view
            _owned=view('autonomy')
            if _owned is None:
                _owned = _read_autonomy_json(
                    "autonomous_portfolio/portfolio.json",
                    _autonomy_data_path("autonomous_portfolio", "portfolio.json"), {}
                ) or {}
            _positions = _owned.get("positions") if isinstance(_owned, dict) else {}
            _positions = _positions if isinstance(_positions, dict) else {}
            if _owned.get('_loading'):
                st.info('Autonomi-portefølje · Verifisert beholdningsoversikt hentes i bakgrunnen.')
            else:
                st.info(
                    f"Autonomi-portefølje · {len(_positions)} beholdninger · "
                    + ("Kun teoretisk" if _owned.get("mode") == "THEORETICAL_ONLY" else "Simulert portefølje")
                    + (" · " + ", ".join(sorted(_positions)[:8]) if _positions else " · Ingen aktive beholdninger")
                )
        except Exception:
            st.warning("Autonomi-portefølje: beholdningsstatus kunne ikke leses. Dette betyr ikke nødvendigvis at porteføljen er tom.")

        with st.expander("Om Autonomi", expanded=False):
            st.write("Autonomi samler analyser og beslutninger. Her utføres ingen ekte handler.")
        with st.expander("Teknisk systemstatus", expanded=False):
            from autonomi_core.runtime.orchestrator import runtime_manifest

            manifest = runtime_manifest()
            st.write(f"Versjon: {manifest.get('version') or '-'}")
            st.write("Status: Aktiv grunnmur")
            st.write("Kjøremodus: Kun teoretisk")
            st.write(f"Områder: {len(manifest.get('domains') or [])}")

    # RC16.34b hotfix: Super Portfolio no longer belongs to Autonomi.
    # Legacy/start-page requests are migrated once to the first-class panel under
    # Marked og signaler, then the Autonomi selector continues without a duplicate.
    requested_direct = str(st.session_state.get("autonomy_core_workspace_slug_v1882") or "").strip()
    if requested_direct == "super_portfolio":
        st.session_state["autonomy_core_workspace_slug_v1882"] = ""
        st.session_state.pop("autonomy_core_workspace_active_slug_v19220_rc7", None)
        st.session_state["active_nav_target_v18674c"] = "market"
        st.session_state["ai_control_center_force_nav_v18663"] = "market"
        st.session_state["ai_control_center_group_v1863m"] = "Marked og signaler"
        st.session_state["ai_control_center_group_v1863aj"] = "Marked og signaler"
        st.session_state["ai_control_center_active_panel_v1863m"] = "🌍 Super Portfolio"
        st.session_state["ai_control_center_active_panel_v1863aj"] = "🌍 Super Portfolio"
        st.session_state["ai_control_center_active_real_panel_v18598"] = "🌍 Super Portfolio"
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
        set_global_navigation_state(
            st, nav="market", group="Marked og signaler", panel="🌍 Super Portfolio", tab="",
        )
        st.rerun()
        return

    # RC13: all requested workspaces are applied before the radio is created;
    # never render a requested workspace through a separate early-return
    # path. The old path rendered the requested page once without establishing
    # the radio state; the next rerun then defaulted to Oversikt. All requests
    # now flow through one selector and one renderer below.
    from autonomy_modes import EXPERT, render_expert_console, render_mode_selector, render_simple_mode, apply_requested_workspace_mode
    apply_requested_workspace_mode(st.session_state, requested_direct)
    interface_mode = render_mode_selector()
    if interface_mode != EXPERT:
        render_simple_mode()
        return

    from navigation_state import (
        AUTONOMY_WORKSPACE_LABEL_BY_SLUG_V19220_RC7,
        AUTONOMY_WORKSPACE_ROUTE_LEASE_KEY_V19220_RC12,
        consume_autonomy_workspace_route_lease_v19220_rc12,
    )
    workspace_labels = dict(AUTONOMY_WORKSPACE_LABEL_BY_SLUG_V19220_RC7)
    if st.session_state.get(AUTONOMY_WORKSPACE_ROUTE_LEASE_KEY_V19220_RC12):
        try:
            from manual_job_background import get_active_status
            lease_status = get_active_status()
        except Exception:
            lease_status = {}
        consume_autonomy_workspace_route_lease_v19220_rc12(
            st.session_state, lease_status,
        )
    requested_workspace = str(st.session_state.get("autonomy_core_workspace_slug_v1882") or "").strip()
    if requested_workspace in workspace_labels:
        # Set the widget key before creation and keep it as the durable active
        # workspace. Clearing only the one-shot request must not clear selection.
        st.session_state["autonomy_core_workspace_v1880"] = workspace_labels[requested_workspace]
        st.session_state["autonomy_core_workspace_slug_v1882"] = ""

    active_label = st.session_state.get("autonomy_core_workspace_v1880") or workspace_labels["overview"]
    if modern:
        groups = {
            "Oversikt": ("overview",),
            "Strategier": ("strategy_lab", "strategy_versions"),
            "Motorstatus": ("engine_details", "architecture"),
        }
        selected_group = next(
            (group for group, slugs in groups.items() if active_label in [workspace_labels[slug] for slug in slugs]),
            None,
        )
        if selected_group:
            group_key = "autonomy_tools_group"
            st.session_state[group_key] = selected_group

            def change_group():
                default_slug = groups[st.session_state[group_key]][0]
                st.session_state["autonomy_core_workspace_v1880"] = workspace_labels[default_slug]

            st.radio("Autonomi-verktøy", list(groups), horizontal=True, key=group_key, on_change=change_group)
            options = [workspace_labels[slug] for slug in groups[selected_group]]
        elif active_label in (workspace_labels["learning_portfolio"], workspace_labels["autonomous_portfolio"]):
            options = [workspace_labels["learning_portfolio"], workspace_labels["autonomous_portfolio"]]
        else:
            options = [active_label]

        if len(options) > 1:
            tool_key = "autonomy_context_tool"
            st.session_state[tool_key] = active_label

            def change_tool():
                st.session_state["autonomy_core_workspace_v1880"] = st.session_state[tool_key]

            st.selectbox("Visning", options, key=tool_key, on_change=change_tool)
        workspace = active_label
        st.caption(f"Aktiv arbeidsflate: {workspace}.")
    else:
        def _open_quick_workspace(slug: str, report_surface: str = "") -> None:
            label = workspace_labels.get(slug)
            if not label:
                return
            st.session_state["autonomy_core_workspace_v1880"] = label
            st.session_state["autonomy_core_workspace_slug_v1882"] = ""
            if report_surface:
                st.session_state["mi_report_surface_v19220_rc1631t"] = report_surface

        st.markdown("#### Hurtigvalg")
        quick_reports, quick_progress, quick_portfolio = st.columns(3)
        quick_reports.button(
            "📚 Rapporter og historikk", type="primary", width="stretch",
            key="autonomy_quick_reports_history_v19220_rc1631t",
            on_click=_open_quick_workspace,
            args=("reports", "Rapporter, historikk og avansert"),
        )
        quick_progress.button(
            "▶️ Kjøring og status", width="stretch",
            key="autonomy_quick_report_progress_v19220_rc1631t",
            on_click=_open_quick_workspace,
            args=("reports", "Kjøring og fremdrift"),
        )
        quick_portfolio.button(
            "💼 Porteføljer", width="stretch",
            key="autonomy_quick_portfolio_v19220_rc1631t",
            on_click=_open_quick_workspace,
            args=("autonomous_portfolio", ""),
        )
        active_label = str(st.session_state.get("autonomy_core_workspace_v1880") or "Oversikt")
        st.caption(f"Aktiv arbeidsflate: {active_label}. Hurtigvalgene åpner de mest brukte områdene med ett trykk.")
        with st.expander("Alle arbeidsflater", expanded=False):
            workspace = st.radio(
                "Velg arbeidsflate",
                list(workspace_labels.values()),
                horizontal=True, key="autonomy_core_workspace_v1880",
            )
    workspace_slug = next(slug for slug, label in workspace_labels.items() if label == workspace)
    st.session_state["autonomy_core_workspace_active_slug_v19220_rc7"] = workspace_slug
    set_global_navigation_state(
        st, nav="autonomy", group="Autonomi", panel="🧠 Autonomi – Kontrollsenter", tab=workspace_slug,
    )
    if workspace == "Oversikt":
        from autonomy_overview import render_autonomy_overview
        render_autonomy_overview()
    elif workspace == "Orkestrering og tidsplan":
        render_autonomous_orchestrator_control_center()
    elif workspace == "Autonom portefølje":
        render_autonomous_portfolio(view="autonomous")
    elif workspace == "Læringsportefølje":
        render_autonomous_portfolio(view="learning")
    elif workspace == "Rapporter":
        from market_intelligence import render_market_intelligence
        render_market_intelligence()
    elif workspace == "Varsler og drift":
        render_alerts_watchlist_control_center_v1869()
        st.divider(); render_performance_dashboard()
    elif workspace == "Strategiversjoner":
        from pages.strategy_versions import render_strategy_versions
        render_strategy_versions(app_context)
    elif workspace == "Strategy Lab":
        from pages.strategy_lab import render_strategy_lab
        render_strategy_lab(app_context)
    elif workspace == "Motorresultater":
        from autonomy_overview import collect_autonomy_overview
        latest = collect_autonomy_overview().get("latest_run") or {}
        st.markdown("### News, Insider og Research")
        st.caption("Detaljvisning av motorbevis fra siste Autonomi-resultat; motorene kjøres av Autonomi.")
        rows = []
        for candidate in list(latest.get("candidates") or [])[:100]:
            raw = candidate.get("raw") if isinstance(candidate.get("raw"), dict) else {}
            rows.append({"Ticker": candidate.get("ticker"), "News": raw.get("news_score"), "Insider": raw.get("insider_score"), "Research": candidate.get("research_score"), "Datakvalitet": candidate.get("data_quality_score")})
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True) if rows else st.info("Ingen siste motorresultater.")
    else:
        render_expert_console()
