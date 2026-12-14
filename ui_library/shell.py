from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class ShellRoute:
    slug: str
    label: str
    target: str
    icon: str


MAIN_ROUTES = (
    ShellRoute("overview", "Start", "dashboard", "⌂"),
    ShellRoute("market", "Marked", "market", "⌁"),
    ShellRoute("portfolio", "Porteføljer", "portfolio", "▣"),
    ShellRoute("reports", "Rapporter", "reports", "▤"),
    ShellRoute("operations", "Drift", "drift_center", "⚙"),
)
DESKTOP_ROUTES = MOBILE_ROUTES = MAIN_ROUTES

AREA_ROUTES = {
    "overview": (
        ShellRoute("superfund", "Superfond", "superfund", "◉"),
    ),
    "market": (
        ShellRoute("quality", "Kvalitet", "quality_valuation", "◆"),
        ShellRoute("ai", "Analyseverktøy", "ai", "◆"),
        ShellRoute("top_picks", "Top Picks", "top_picks", "★"),
        ShellRoute("findings", "Funn", "findings", "▥"),
        ShellRoute("alpha_radar", "Alpha Radar", "alpha_radar", "⌁"),
    ),
    "portfolio": (
        ShellRoute("superfund", "Superfond", "superfund", "◉"),
        ShellRoute("super_portfolio", "Super Portfolio", "super_portfolio", "◈"),
        ShellRoute("paper", "Paper Trading", "paper_trading", "◇"),
        ShellRoute("autonomous_portfolio", "Autonom portefølje", "autonomous_portfolio", "◈"),
        ShellRoute("autonomy", "Autonomi og strategier", "autonomy", "◈"),
    ),
    "operations": (
        ShellRoute("job_schedule", "Planlegger", "job_schedule", "◷"),
        ShellRoute("alerts", "Varsler", "alerts", "!"),
        ShellRoute("approvals", "Godkjenninger", "approvals", "✓"),
        ShellRoute("settings", "Innstillinger og Full stopp", "system", "⚙"),
        ShellRoute("database", "Databasevedlikehold", "database_maintenance", "▤"),
    ),
}
AREA_SECTIONS = {
    "market": ("Signaler", {"top_picks", "findings", "alpha_radar"}),
    "portfolio": ("Autonomi", {"autonomous_portfolio", "autonomy"}),
    "operations": ("Jobber og varsler", {"job_schedule", "alerts", "approvals"}),
}
_LEGACY_TARGETS = {
    item.slug: item.target
    for item in (*MAIN_ROUTES, *(route for routes in AREA_ROUTES.values() for route in routes))
}

# Keep page routing distinct from the selected navigation area. In particular
# quality and reports use their page routes for old report links.
_PAGE_ALIASES = {
    "paper": "portfolio", "paper_trading": "portfolio", "super_portfolio": "market",
    "superportfolio": "market", "long_engine": "market", "analysis": "market",
    "top_picks": "market", "findings": "market", "quality_valuation": "quality",
    "control_center": "overview", "system": "operations", "settings": "operations",
    "jobs": "operations", "approvals": "autonomy", "fx_alerts": "market",
    "drift_center": "operations", "database_maintenance": "operations",
    "alpha_radar": "market", "autonomous_portfolio": "portfolio", "job_schedule": "operations",
}
_PAGE_ROUTES = {item.slug for item in MAIN_ROUTES} | {"superfund", "quality", "autonomy", "alerts", "more"}


def canonical_shell_route(value: str) -> str:
    slug = str(value or "overview").strip().lower().replace("-", "_")
    return _PAGE_ALIASES.get(slug, slug if slug in _PAGE_ROUTES else "overview")


def navigation_area(route: str, state) -> str:
    target = str(route or "").strip().lower()
    if target in {"super_portfolio", "superportfolio"} or (
        target == "market" and state.get("ai_control_center_active_panel_v1863aj") == "🌍 Super Portfolio"
    ):
        return "portfolio"
    if target in {"alerts", "fx_alerts", "approvals", "jobs", "system", "database_maintenance"}:
        return "operations"
    if target in {"autonomy", "autonomous", "autonomi"}:
        if state.get("show_interim_research_findings"):
            return "market"
        workspace = state.get("autonomy_core_workspace_slug_v1882") or state.get(
            "autonomy_core_workspace_active_slug_v19220_rc7"
        )
        if workspace in {"learning_portfolio", "autonomous_portfolio"}:
            return "portfolio"
        if workspace == "reports":
            return "reports"
        if workspace in {"operations", "orchestrator"}:
            return "operations"
        return "portfolio"
    if target == "control_center":
        group = state.get("ai_control_center_group_v1863aj")
        if group == "System":
            return "operations"
        panel = state.get("ai_control_center_active_panel_v1863aj") or ""
        if "Porteføljeanalyse" in panel:
            return "portfolio"
        return "market"
    if target == "ai":
        return "market"
    page = canonical_shell_route(target)
    return {"superfund": "portfolio", "quality": "market"}.get(page, page)


def use_v2_shell() -> bool:
    # Aurora is the production shell after PR #15. The old rollout flag may
    # still exist as ``0`` on long-lived Render services, which previously
    # made production silently fall back to the legacy dashboard even though
    # main contained the new UI. Keep the flag outside production for local
    # rollback/testing, but make the deployed UI deterministic.
    if os.getenv("APP_ENVIRONMENT", "").strip().lower() == "production":
        return True
    return os.getenv("AA_UI_SHELL_V2","1").strip().lower() not in {"0","false","no","off"}

def navigate_to(st_module, target: str) -> None:
    """Queue the same explicit route event for the header, rail and shortcuts."""
    state = st_module.session_state
    state["navigation_user_revision_v19143"] = int(state.get("navigation_user_revision_v19143", 0)) + 1
    state["active_nav_target_v18674c"] = target
    state["ai_control_center_force_nav_v18663"] = target
    state.pop("ai_control_center_last_applied_nav_v19016", None)
    state.pop("ai_control_center_route_lock_v19220_rc6", None)
    state.pop("autonomy_workspace_route_lease_v19220_rc12", None)
    state["mobile_nav_last_choice_v19015"] = target
    state.pop("show_interim_research_findings", None)
    if target == "autonomy":
        state["autonomy_core_workspace_slug_v1882"] = "overview"
        state["autonomy_core_workspace_active_slug_v19220_rc7"] = "overview"
    from navigation_state import queue_global_navigation_route_v19220_rc14, set_global_navigation_state

    queue_global_navigation_route_v19220_rc14(
        st_module, source="AURORA_MOBILE_NAV_RC1633O",
        route={"nav": target, "group": "", "panel": "", "tab": "", "subtab": ""},
    )
    for key in ("qv_reports", "qv_report_run", "mobile_nav", "panel", "tab", "subtab"):
        st_module.query_params.pop(key, None)
    set_global_navigation_state(st_module, nav=target, group="", panel="", tab="", subtab="")

def render_shell(st_module, route: str, status=None) -> str:
    current = canonical_shell_route(route)
    state = getattr(st_module, "session_state", {})
    area = navigation_area(route, state)

    def menu_html(css):
        links = []
        for item in MAIN_ROUTES:
            active = ' aria-current="page"' if item.slug == area else ""
            links.append(
                f'<a href="?aa_nav={item.target}" target="_self" '
                f'class="aa-ui-nav-link aa-module-{item.slug}"{active}>{item.label}</a>'
            )
        return f'<nav class="{css}" aria-label="Hovednavigasjon">{"".join(links)}</nav>'

    if not all(hasattr(st_module, name) for name in ("container", "columns", "button", "session_state", "query_params")):
        st_module.markdown(menu_html("aa-desktop-nav"), unsafe_allow_html=True)
        st_module.markdown(menu_html("aa-mobile-nav"), unsafe_allow_html=True)
        return current

    for surface in ("desktop", "mobile"):
        with st_module.container(key=f"aa_{surface}_nav_native"):
            for col, item in zip(st_module.columns(len(MAIN_ROUTES), gap="small"), MAIN_ROUTES):
                with col:
                    label = f"{item.icon}\n{item.label}" if surface == "mobile" else item.label
                    st_module.button(
                        label, key=f"aa_{surface}_nav_{item.slug}", width="stretch",
                        type="primary" if item.slug == area else "secondary",
                        on_click=navigate_to, args=(st_module, item.target),
                    )

    # Contextual choices use the same destinations on mobile and desktop.
    def render_shortcuts(items):
        for offset in range(0, len(items), 3):
            for col, item in zip(st_module.columns(3, gap="small"), items[offset:offset + 3]):
                with col:
                    st_module.button(
                        item.label, key=f"aa_area_nav_{item.slug}", width="stretch",
                        on_click=navigate_to, args=(st_module, item.target),
                    )

    is_admin = bool((status or {}).get("is_admin"))
    shortcuts = [item for item in AREA_ROUTES.get(area, ()) if item.slug != "database" or is_admin]
    section, grouped_slugs = AREA_SECTIONS.get(area, ("", set()))
    if shortcuts:
        with st_module.container(key="aa_area_nav"):
            render_shortcuts([item for item in shortcuts if item.slug not in grouped_slugs])
            grouped = [item for item in shortcuts if item.slug in grouped_slugs]
            if grouped and hasattr(st_module, "expander"):
                with st_module.expander(section, expanded=any(item.target == route for item in grouped)):
                    render_shortcuts(grouped)
            elif grouped:
                render_shortcuts(grouped)
    return current
