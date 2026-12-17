"""Global navigation/query-state helpers for AI Aksje Analyzer Pro.

v18.6.74e goal:
- Browser refresh/F5 should restore current main area, panel and inner tab across all main panels.
- Authentication tokens must never be preserved in navigation URLs.
- Query parameters are additive: aa_nav, aa_group, aa_panel, aa_tab, aa_subtab.
"""
from __future__ import annotations

from datetime import datetime
import json
import logging
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlencode

from app_version import APP_VERSION
from auth_persistence import atomic_write_json
from quality_stability_contract import is_supported_deep_link_nav
from storage_architecture import runtime_data_path

logger = logging.getLogger(__name__)

QUERY_KEYS_V18674C = ("aa_nav", "aa_group", "aa_panel", "aa_tab", "aa_subtab")
SESSION_KEYS_V18674E = ("active_nav_target_v18674c", "ai_control_center_group_v1863aj", "ai_control_center_active_panel_v1863aj", "paper_trading_active_tab_slug_v18674c", "ai_discovery_active_tab_slug_v18674c")
AUTONOMY_NAV = "autonomy"
AUTONOMY_GROUP = "Autonomi"
AUTONOMY_PANEL = "🧠 Autonomi – Kontrollsenter"
AUTONOMY_WORKSPACE_ROUTE_LEASE_KEY_V19220_RC12 = "autonomy_workspace_route_lease_v19220_rc12"
GLOBAL_NAVIGATION_ROUTE_LEASE_KEY_V19220_RC14 = "global_navigation_route_lease_v19220_rc14"
AUTONOMY_NAV_ALIASES = {"autonomy", "autonomous", "autonomi"}
AUTONOMY_PANEL_ALIASES = {
    AUTONOMY_PANEL: "overview",
    "🧠 Autonomi – Learning Portfolio": "learning_portfolio",
    "🚦 Autonomi – Orchestrator & Scheduler": "orchestrator",
    "Autonomi – Learning Portfolio": "learning_portfolio",
    "Autonomi – Orchestrator & Scheduler": "orchestrator",
}


# v19.22.0 RC7: one canonical URL route per visible control-center panel.
# The previous outer renderer wrote ``control_center`` while inner workspaces
# wrote routes such as ``autonomy``. That route ping-pong could trigger extra
# Streamlit reruns, preserve stale DOM during refresh and restore the wrong page.
CANONICAL_NAV_BY_PANEL_V19220_RC7 = {
    AUTONOMY_PANEL: AUTONOMY_NAV,
    "💱 Valutavarsler": "fx_alerts",
    "Top Picks": "top_picks",
    "⭐ Analyse – Top Picks": "top_picks",
    "Long Engine": "long_engine",
    "📈 Analyse – Long Engine": "long_engine",
    "🔍 Marked – Market Scanner": "market",
    "🌍 Super Portfolio": "market",
    "AI Kandidattest": "analysis",
    "🤖 AI – Kandidattest": "analysis",
    "Paper Trading og kontroll": "paper_trading",
    "System/admin": "system",
    "⚙️ Innstillinger – System/admin": "system",
}

AUTONOMY_WORKSPACE_LABEL_BY_SLUG_V19220_RC7 = {
    "overview": "Oversikt",
    "reports": "Rapporter",
    "orchestrator": "Orkestrering og tidsplan",
    "autonomous_portfolio": "Autonom portefølje",
    "learning_portfolio": "Læringsportefølje",
    "architecture": "Ekspertkontroll",
    "operations": "Varsler og drift",
    "strategy_versions": "Strategiversjoner",
    "strategy_lab": "Strategy Lab",
    "engine_details": "Motorresultater",
}
AUTONOMY_WORKSPACE_SLUG_BY_LABEL_V19220_RC7 = {
    label: slug for slug, label in AUTONOMY_WORKSPACE_LABEL_BY_SLUG_V19220_RC7.items()
}
REPORT_SURFACE_LABEL_BY_SLUG_V19220_RC1631T = {
    "report_history": "Rapporter, historikk og avansert",
    "report_progress": "Kjøring og fremdrift",
    "report_archive": "Hurtigarkiv og komplett ZIP",
}
REPORT_SURFACE_SLUG_BY_LABEL_V19220_RC1631T = {
    label: slug for slug, label in REPORT_SURFACE_LABEL_BY_SLUG_V19220_RC1631T.items()
}

def canonical_shell_route(value: Any) -> str:
    """Normalize legacy top-level routes to the A+B shell contract."""
    from ui_library.shell import canonical_shell_route as _canonical
    return _canonical(str(value or ""))


def canonical_nav_for_panel_v19220_rc7(group: Any = "", panel: Any = "", fallback: Any = "control_center") -> str:
    """Return the single canonical route for a visible control-center panel."""
    group_s = str(group or "").strip()
    panel_s = str(panel or "").strip()
    mapped = CANONICAL_NAV_BY_PANEL_V19220_RC7.get(panel_s)
    if mapped:
        return mapped
    if group_s == AUTONOMY_GROUP and panel_s == AUTONOMY_PANEL:
        return AUTONOMY_NAV
    return str(fallback or "control_center").strip().lower() or "control_center"


def apply_route_tab_to_session_state_v19220_rc7(
    session_state,
    *,
    nav: Any = "",
    panel: Any = "",
    tab: Any = "",
    subtab: Any = "",
) -> bool:
    """Restore a URL/file tab only into the workspace that owns that route.

    Older bootstrap code copied every ``aa_tab`` into Autonomi, Paper Trading
    and AI Discovery simultaneously. A refresh could therefore contaminate
    unrelated workspaces. RC7 keeps tab state route-scoped.
    """
    nav_s = str(nav or "").strip().lower()
    panel_s = str(panel or "").strip()
    tab_s = str(tab or "").strip()
    subtab_s = str(subtab or "").strip()
    if not tab_s and not subtab_s:
        return False

    changed = False
    if nav_s == "superfund":
        if tab_s:
            session_state["sf_section"] = tab_s
        return bool(tab_s)
    if panel_s == AUTONOMY_PANEL or nav_s in AUTONOMY_NAV_ALIASES | {"reports", "jobs", "portfolio", "approvals", "operations"}:
        if tab_s:
            session_state["autonomy_core_workspace_slug_v1882"] = tab_s
            changed = True
        if subtab_s in REPORT_SURFACE_LABEL_BY_SLUG_V19220_RC1631T:
            session_state["mi_report_surface_v19220_rc1631t"] = REPORT_SURFACE_LABEL_BY_SLUG_V19220_RC1631T[subtab_s]
            changed = True
    elif panel_s == "Paper Trading og kontroll" or nav_s in {"paper", "paper_trading", "papertrading"}:
        if tab_s:
            session_state["paper_trading_active_tab_slug_v18674c"] = tab_s
            changed = True
        if subtab_s:
            session_state["paper_trading_active_subtab_slug_v18674c"] = subtab_s
            changed = True
    elif "AI Discovery" in panel_s:
        if tab_s:
            session_state["ai_discovery_active_tab_slug_v18674c"] = tab_s
            changed = True
    return changed


def current_route_tab_from_session_v19220_rc7(session_state, *, nav: Any = "", panel: Any = "") -> tuple[str, str]:
    """Read only the tab state owned by the currently visible route."""
    nav_s = str(nav or "").strip().lower()
    panel_s = str(panel or "").strip()
    if nav_s == "superfund":
        return str(session_state.get("sf_section") or ""), ""
    if panel_s == AUTONOMY_PANEL or nav_s in AUTONOMY_NAV_ALIASES | {"reports", "jobs", "portfolio", "approvals", "operations"}:
        slug = str(session_state.get("autonomy_core_workspace_active_slug_v19220_rc7") or "").strip()
        if not slug:
            label = str(session_state.get("autonomy_core_workspace_v1880") or "").strip()
            slug = AUTONOMY_WORKSPACE_SLUG_BY_LABEL_V19220_RC7.get(label, "")
        if not slug:
            slug = str(session_state.get("autonomy_core_workspace_slug_v1882") or "").strip()
        report_surface = ""
        if slug == "reports":
            report_surface = REPORT_SURFACE_SLUG_BY_LABEL_V19220_RC1631T.get(
                str(session_state.get("mi_report_surface_v19220_rc1631t") or ""), ""
            )
        return slug, report_surface
    if panel_s == "Paper Trading og kontroll" or nav_s in {"paper", "paper_trading", "papertrading"}:
        return (
            str(session_state.get("paper_trading_active_tab_slug_v18674c") or "").strip(),
            str(session_state.get("paper_trading_active_subtab_slug_v18674c") or "").strip(),
        )
    if "AI Discovery" in panel_s:
        return str(session_state.get("ai_discovery_active_tab_slug_v18674c") or "").strip(), ""
    return "", ""


def _plain_query_params(st) -> dict[str, str]:
    try:
        raw = dict(st.query_params)
    except Exception:
        try:
            raw = {k: v[0] if isinstance(v, list) and v else v for k, v in st.experimental_get_query_params().items()}
        except Exception:
            raw = {}
    out: dict[str, str] = {}
    for key, value in (raw or {}).items():
        if isinstance(value, (list, tuple)):
            out[str(key)] = str(value[0]) if value else ""
        else:
            out[str(key)] = str(value)
    return out


def normalize_navigation_values(
    nav: Any = "", group: Any = "", panel: Any = "", tab: Any = "", subtab: Any = "",
) -> dict[str, str]:
    """Map legacy Autonomy routes to the canonical v18.8.2 route."""
    nav_s, group_s, panel_s = str(nav or "").strip(), str(group or "").strip(), str(panel or "").strip()
    tab_s, subtab_s = str(tab or "").strip(), str(subtab or "").strip()
    if nav_s.casefold() in AUTONOMY_NAV_ALIASES or panel_s in AUTONOMY_PANEL_ALIASES:
        legacy_workspace = AUTONOMY_PANEL_ALIASES.get(panel_s, "")
        nav_s, group_s, panel_s = AUTONOMY_NAV, AUTONOMY_GROUP, AUTONOMY_PANEL
        if legacy_workspace and legacy_workspace != "overview" and not tab_s:
            tab_s = legacy_workspace
    return {"nav": nav_s, "group": group_s, "panel": panel_s, "tab": tab_s, "subtab": subtab_s}


def get_global_navigation_state(st) -> dict[str, str]:
    params = _plain_query_params(st)
    # v18.6.74d: allow old query names as read-only fallback, but only write aa_* keys.
    nav = str(params.get("aa_nav") or params.get("mobile_nav") or "").strip()
    group = str(params.get("aa_group") or "").strip()
    panel = str(params.get("aa_panel") or params.get("panel") or "").strip()
    tab = str(params.get("aa_tab") or params.get("tab") or "").strip()
    subtab = str(params.get("aa_subtab") or params.get("subtab") or "").strip()
    return normalize_navigation_values(nav, group, panel, tab, subtab)


def set_global_navigation_state(
    st,
    *,
    nav: Any | None = None,
    group: Any | None = None,
    panel: Any | None = None,
    tab: Any | None = None,
    subtab: Any | None = None,
) -> None:
    """Set only navigation query keys and remove legacy authentication tokens.

    v18.6.74e: Do not write query params when they already have the same
    values. Streamlit reruns on query-param writes, so repeated no-op writes can
    make the app feel slow.
    """
    updates = {
        "aa_nav": nav,
        "aa_group": group,
        "aa_panel": panel,
        "aa_tab": tab,
        "aa_subtab": subtab,
    }
    try:
        current = _plain_query_params(st)
        sensitive_removed = False
        for sensitive_key in ("remember_token", "remember_bootstrap"):
            if sensitive_key in current:
                try:
                    del st.query_params[sensitive_key]
                    sensitive_removed = True
                except Exception:
                    pass
                current.pop(sensitive_key, None)
        changed = sensitive_removed
        for key, value in updates.items():
            if value is None:
                continue
            value_s = str(value or "").strip()
            current_s = str(current.get(key, "") or "").strip()
            if value_s and current_s != value_s:
                changed = True
                break
            if not value_s and key in current:
                changed = True
                break
        if not changed:
            return
        next_params = dict(current)
        for key, value in updates.items():
            if value is None:
                continue
            value_s = str(value or "").strip()
            if value_s:
                next_params[key] = value_s
            else:
                next_params.pop(key, None)
        if hasattr(st.query_params, "from_dict"):
            st.query_params.from_dict(next_params)
        else:
            st.query_params.clear()
            st.query_params.update(next_params)
    except Exception as exc:
        logger.warning("Could not update navigation query parameters (%s)", type(exc).__name__)


def current_navigation_snapshot_v19220_rc14(st) -> dict[str, str]:
    """Return the best available visible route without touching widget keys.

    The URL is authoritative on browser refresh, while session state is the
    most recent source during an action-triggered rerun.  The snapshot is
    application-owned and can therefore be queued safely after widgets have
    already been instantiated.
    """
    url_state = get_global_navigation_state(st)
    state = st.session_state
    nav = str(
        state.get("active_nav_target_v18674c")
        or state.get("ai_control_center_force_nav_v18663")
        or url_state.get("nav")
        or ""
    ).strip().lower()
    group = str(
        state.get("ai_control_center_group_v1863aj")
        or state.get("ai_control_center_group_v1863m")
        or url_state.get("group")
        or ""
    ).strip()
    panel = str(
        state.get("ai_control_center_active_panel_v1863aj")
        or state.get("ai_control_center_active_panel_v1863m")
        or state.get("ai_control_center_active_real_panel_v18598")
        or url_state.get("panel")
        or ""
    ).strip()
    tab, subtab = current_route_tab_from_session_v19220_rc7(
        state, nav=nav, panel=panel,
    )
    tab = str(tab or url_state.get("tab") or "").strip()
    subtab = str(subtab or url_state.get("subtab") or "").strip()
    return normalize_navigation_values(nav, group, panel, tab, subtab)


def queue_global_navigation_route_v19220_rc14(
    st,
    *,
    source: str = "ACTION_RERUN_RC14",
    route: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Queue the visible route for the next full application run.

    This function intentionally does not write Streamlit widget keys.  It is
    safe to call from any button handler, including handlers rendered after
    the navigation radios/selectboxes.
    """
    raw = route or current_navigation_snapshot_v19220_rc14(st)
    snapshot = normalize_navigation_values(
        raw.get("nav"), raw.get("group"), raw.get("panel"),
        raw.get("tab"), raw.get("subtab"),
    )
    if not any(snapshot.values()):
        return snapshot
    payload = {**snapshot, "source": str(source or "ACTION_RERUN_RC14")}
    st.session_state[GLOBAL_NAVIGATION_ROUTE_LEASE_KEY_V19220_RC14] = payload
    return snapshot


def consume_global_navigation_route_v19220_rc14(st) -> bool:
    """Apply a queued global route before navigation widgets are created."""
    route = st.session_state.pop(GLOBAL_NAVIGATION_ROUTE_LEASE_KEY_V19220_RC14, None)
    if not isinstance(route, dict):
        return False
    normalized = normalize_navigation_values(
        route.get("nav"), route.get("group"), route.get("panel"),
        route.get("tab"), route.get("subtab"),
    )
    nav = normalized["nav"]
    group = normalized["group"]
    panel = normalized["panel"]
    tab = normalized["tab"]
    subtab = normalized["subtab"]
    state = st.session_state
    if nav:
        state["active_nav_target_v18674c"] = nav
        state["ai_control_center_force_nav_v18663"] = nav
        if str(route.get("source") or "").startswith("AURORA_MOBILE_NAV"):
            state.pop("ai_control_center_last_applied_nav_v19016", None)
        else:
            state["ai_control_center_last_applied_nav_v19016"] = nav
        state["mobile_nav_last_choice_v19015"] = nav
    if group:
        state["ai_control_center_group_v1863m"] = group
        state["ai_control_center_group_v1863aj"] = group
    if panel:
        state["ai_control_center_active_panel_v1863m"] = panel
        state["ai_control_center_active_panel_v1863aj"] = panel
        state["ai_control_center_active_real_panel_v18598"] = panel
        state["ai_control_center_route_lock_v19220_rc6"] = {
            "nav": nav,
            "group": group,
            "panel": panel,
            "tab": tab,
            "subtab": subtab,
            "source": str(route.get("source") or "ACTION_RERUN_RC14"),
        }
    apply_route_tab_to_session_state_v19220_rc7(
        state, nav=nav, panel=panel, tab=tab, subtab=subtab,
    )
    set_global_navigation_state(
        st, nav=nav, group=group, panel=panel, tab=tab, subtab=subtab,
    )
    state["navigation_last_source_v19143"] = str(route.get("source") or "ACTION_RERUN_RC14")
    return True


def install_navigation_rerun_guard_v19220_rc14(st) -> bool:
    """Wrap full-app ``st.rerun`` calls with one route-preservation lease.

    The guard covers existing menus without requiring 190+ individual button
    handlers to implement their own route code. Fragment-only reruns remain
    untouched. Explicit route helpers still win because they update the route
    before invoking ``st.rerun``.
    """
    marker = "_ai_aksje_navigation_rerun_guard_v19220_rc14"
    original_marker = "_ai_aksje_original_rerun_v19220_rc14"
    if bool(getattr(st, marker, False)):
        return False
    original = getattr(st, "rerun", None)
    if not callable(original):
        return False

    def guarded_rerun(*args, **kwargs):
        if str(kwargs.get("scope") or "app").strip().lower() != "fragment":
            try:
                # Explicit navigation wins over the still-visible old panel.
                if not st.session_state.get(GLOBAL_NAVIGATION_ROUTE_LEASE_KEY_V19220_RC14):
                    queue_global_navigation_route_v19220_rc14(
                        st, source="GLOBAL_ST_RERUN_GUARD_RC14",
                    )
            except Exception:
                pass
        return original(*args, **kwargs)

    setattr(st, original_marker, original)
    setattr(st, "rerun", guarded_rerun)
    setattr(st, marker, True)
    return True



def queue_autonomy_workspace_route_lease_v19220_rc12(
    session_state,
    *,
    workspace_slug: str = "reports",
    execution_id: str = "",
    source: str = "REPORT_ACTION_RC12",
) -> dict[str, str]:
    """Keep one Autonomy workspace stable across the job-start rerun lifecycle.

    The lease is application-owned state.  It is consumed before the Autonomy
    workspace radio is instantiated, so it never mutates a Streamlit widget key
    after creation.  A lease tied to an execution remains active while that
    execution is non-terminal and is released after its terminal state has been
    rendered once.
    """
    slug = str(workspace_slug or "reports").strip() or "reports"
    lease = {
        "workspace_slug": slug,
        "execution_id": str(execution_id or "").strip(),
        "source": str(source or "REPORT_ACTION_RC12"),
    }
    session_state[AUTONOMY_WORKSPACE_ROUTE_LEASE_KEY_V19220_RC12] = lease
    return lease


def consume_autonomy_workspace_route_lease_v19220_rc12(
    session_state,
    active_status: Any | None = None,
) -> bool:
    """Apply the RC12 workspace lease before the workspace radio is created."""
    lease = session_state.get(AUTONOMY_WORKSPACE_ROUTE_LEASE_KEY_V19220_RC12)
    if not isinstance(lease, dict):
        return False
    slug = str(lease.get("workspace_slug") or "reports").strip() or "reports"
    label = AUTONOMY_WORKSPACE_LABEL_BY_SLUG_V19220_RC7.get(slug)
    if not label:
        session_state.pop(AUTONOMY_WORKSPACE_ROUTE_LEASE_KEY_V19220_RC12, None)
        return False

    status = dict(active_status or {}) if isinstance(active_status, dict) else {}
    leased_execution = str(lease.get("execution_id") or "").strip()
    status_execution = str(status.get("execution_id") or "").strip()
    status_state = str(status.get("state") or "").upper()

    # Always apply at least once.  This closes the gap between accepting the
    # job and the first durable status read on the following Streamlit run.
    session_state["autonomy_core_workspace_slug_v1882"] = slug
    session_state["autonomy_core_workspace_v1880"] = label
    session_state["autonomy_core_workspace_active_slug_v19220_rc7"] = slug

    terminal = {"COMPLETED", "FAILED", "CANCELLED"}
    if not leased_execution:
        session_state.pop(AUTONOMY_WORKSPACE_ROUTE_LEASE_KEY_V19220_RC12, None)
    elif status_execution == leased_execution and status_state in terminal:
        # The widget key has now been set safely for the terminal render.  Its
        # own value remains Rapporter after the one-shot lease is released.
        session_state.pop(AUTONOMY_WORKSPACE_ROUTE_LEASE_KEY_V19220_RC12, None)
    elif status_execution and status_execution != leased_execution:
        # A newer accepted job owns the durable active pointer.  Do not let an
        # old lease force the page indefinitely.
        session_state.pop(AUTONOMY_WORKSPACE_ROUTE_LEASE_KEY_V19220_RC12, None)
    return True


def pin_autonomy_workspace_route_v19220_rc12(
    st,
    *,
    workspace_slug: str = "reports",
    public_nav: str = "reports",
    execution_id: str = "",
) -> None:
    """Queue an Autonomy route and optional execution-bound workspace lease."""
    slug = str(workspace_slug or "reports").strip() or "reports"
    nav = str(public_nav or "reports").strip().lower() or "reports"
    label = AUTONOMY_WORKSPACE_LABEL_BY_SLUG_V19220_RC7.get(slug, "Rapporter")
    state = st.session_state

    updates = {
        "active_nav_target_v18674c": nav,
        "ai_control_center_force_nav_v18663": nav,
        "ai_control_center_last_applied_nav_v19016": nav,
        "ai_control_center_group_v1863m": AUTONOMY_GROUP,
        "ai_control_center_active_panel_v1863m": AUTONOMY_PANEL,
        "ai_control_center_active_real_panel_v18598": AUTONOMY_PANEL,
        "ai_control_center_group_v1863aj": AUTONOMY_GROUP,
        "ai_control_center_active_panel_v1863aj": AUTONOMY_PANEL,
        # RC13: this helper runs from buttons inside an already rendered
        # Autonomi workspace. Never mutate the Streamlit radio widget key here.
        # The application-owned slug and route lease are consumed before the
        # radio is created on the following rerun.
        "autonomy_core_workspace_slug_v1882": slug,
        "autonomy_core_workspace_active_slug_v19220_rc7": slug,
        "mobile_nav_last_choice_v19015": nav,
        "ai_control_center_menu_open_v1863ag": False,
        "navigation_last_source_v19143": "REPORT_ACTION_ROUTE_LEASE_RC12",
        "ai_control_center_route_lock_v19220_rc6": {
            "nav": AUTONOMY_NAV,
            "group": AUTONOMY_GROUP,
            "panel": AUTONOMY_PANEL,
            "tab": slug,
            "public_nav": nav,
            "source": "REPORT_ACTION_ROUTE_LEASE_RC12",
        },
    }
    for key, value in updates.items():
        state[key] = value
    queue_autonomy_workspace_route_lease_v19220_rc12(
        state, workspace_slug=slug, execution_id=execution_id,
    )
    set_global_navigation_state(
        st, nav=AUTONOMY_NAV, group=AUTONOMY_GROUP, panel=AUTONOMY_PANEL,
        tab=slug, subtab="",
    )


def pin_autonomy_workspace_route_v19220_rc13(
    st,
    *,
    workspace_slug: str = "reports",
    public_nav: str = "reports",
    execution_id: str = "",
) -> None:
    """RC13 route helper: queue state only; widget keys change before render."""
    pin_autonomy_workspace_route_v19220_rc12(
        st, workspace_slug=workspace_slug, public_nav=public_nav,
        execution_id=execution_id,
    )


def pin_autonomy_workspace_route_v19220_rc11(
    st,
    *,
    workspace_slug: str = "reports",
    public_nav: str = "reports",
    execution_id: str = "",
) -> None:
    """Backward-compatible alias for the RC12 route lease."""
    pin_autonomy_workspace_route_v19220_rc12(
        st, workspace_slug=workspace_slug, public_nav=public_nav,
        execution_id=execution_id,
    )


def pin_autonomy_workspace_route_v19220_rc9(
    st,
    *,
    workspace_slug: str = "reports",
    public_nav: str = "reports",
    execution_id: str = "",
) -> None:
    """Backward-compatible alias for the RC12 route lease."""
    pin_autonomy_workspace_route_v19220_rc12(
        st, workspace_slug=workspace_slug, public_nav=public_nav,
        execution_id=execution_id,
    )


def clear_global_navigation_state(st, *, keep_nav: bool = False) -> None:
    keys = list(QUERY_KEYS_V18674C)
    if keep_nav and "aa_nav" in keys:
        keys.remove("aa_nav")
    try:
        for key in keys:
            if key in st.query_params:
                del st.query_params[key]
    except Exception:
        pass


def slugify_state_value(value: Any) -> str:
    raw = str(value or "").strip().lower()
    repl = {
        "æ": "ae",
        "ø": "o",
        "å": "a",
        "ä": "a",
        "ö": "o",
        "é": "e",
    }
    for src, dst in repl.items():
        raw = raw.replace(src, dst)
    out = []
    for ch in raw:
        out.append(ch if ch.isalnum() else "_")
    slug = "".join(out)
    while "__" in slug:
        slug = slug.replace("__", "_")
    return slug.strip("_")

# v19.14.4: keys that background status refreshes are never allowed to change.
NAVIGATION_GUARD_KEYS_V19144 = (
    "active_nav_target_v18674c",
    "ai_control_center_group_v1863m",
    "ai_control_center_group_v1863aj",
    "ai_control_center_active_panel_v1863m",
    "ai_control_center_active_panel_v1863aj",
    "ai_control_center_active_real_panel_v18598",
    "ai_control_center_group_radio_v1863aj",
    "autonomy_core_workspace_slug_v1882",
    "paper_trading_active_tab_slug_v18674c",
    "paper_trading_active_subtab_slug_v18674c",
    "ai_discovery_active_tab_slug_v18674c",
    "mobile_nav_last_choice_v19015",
)


def capture_navigation_checkpoint_v19144(st) -> dict[str, Any]:
    """Capture user-owned navigation before a background-only fragment refresh."""
    values = {key: st.session_state.get(key) for key in NAVIGATION_GUARD_KEYS_V19144}
    for key in list(st.session_state.keys()):
        if str(key).startswith("ai_control_center_panel_radio_v1863aj_"):
            values[str(key)] = st.session_state.get(key)
    return {
        "revision": int(st.session_state.get("navigation_user_revision_v19143", 0) or 0),
        "values": values,
    }


def restore_navigation_checkpoint_v19144(st, checkpoint: dict[str, Any] | None) -> bool:
    """Restore navigation only when no user click occurred during the refresh."""
    if not isinstance(checkpoint, dict):
        return False
    before_revision = int(checkpoint.get("revision", 0) or 0)
    current_revision = int(st.session_state.get("navigation_user_revision_v19143", 0) or 0)
    if current_revision != before_revision:
        return False
    values = checkpoint.get("values") or {}
    if not isinstance(values, dict):
        return False
    for key, value in values.items():
        # Streamlit forbids even assigning the same value to a widget key
        # after that widget was constructed. A background fragment normally
        # changed nothing; leave those keys untouched instead of crashing.
        if st.session_state.get(key) == value:
            continue
        if value is None:
            st.session_state.pop(key, None)
        else:
            st.session_state[key] = value
    st.session_state["navigation_last_source_v19143"] = "BACKGROUND_PRESERVED"
    return True


def mobile_nav_href(st, nav: str) -> str:
    params = _plain_query_params(st)
    for key in (
        *QUERY_KEYS_V18674C, "remember_token", "remember_bootstrap",
        "panel", "tab", "subtab", "qv_reports", "qv_report_run",
    ):
        params.pop(key, None)
    params["mobile_nav"] = str(nav)
    return "?" + urlencode(params)


def _ui_state_path(st) -> Path:
    """Find the signed-in user's local navigation file."""
    user = st.session_state.get("auth_user") or {}
    username = re.sub(r"[^A-Za-z0-9._-]+", "_", str(user.get("username") or "anonymous")).strip("._") or "anonymous"
    return runtime_data_path("ui_state", f"{username}.json")


def load_ui_state(st) -> dict:
    try:
        data = json.loads(_ui_state_path(st).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as exc:
        logger.warning("Could not read saved navigation state (%s)", type(exc).__name__)
        return {}


def persist_ui_state(st, nav: str = "", panel: str = "", group: str = "", tab: str = "", subtab: str = "") -> None:
    """Store the active route as the fallback for a new session without a deep link."""
    try:
        state = st.session_state
        active_nav = str(nav or state.get("active_nav_target_v18674c") or "")
        active_panel = str(panel or state.get("ai_control_center_active_panel_v1863aj") or "")
        active_group = str(group or state.get("ai_control_center_group_v1863aj") or "")
        route_tab, route_subtab = current_route_tab_from_session_v19220_rc7(
            state, nav=active_nav, panel=active_panel,
        )
        payload = {
            "nav": active_nav,
            "panel": active_panel,
            "group": active_group,
            "tab": str(tab or route_tab),
            "subtab": str(subtab or route_subtab),
            "version": APP_VERSION,
        }
        existing = load_ui_state(st)
        existing.pop("saved_at", None)
        if payload != existing:
            atomic_write_json(_ui_state_path(st), {
                **payload, "saved_at": datetime.now().isoformat(timespec="seconds"),
            })
    except Exception as exc:
        logger.warning("Could not save navigation state (%s)", type(exc).__name__)


def clear_legacy_panel_query(st) -> None:
    """v18.6.61: no-op for desktop navigation.

    Earlier versions wrote panel=... to the URL. That preserved refresh, but it
    also kept forcing Long Engine back on every rerun and made sidebar buttons
    and Lukk oppgave appear dead. Refresh persistence now comes from
    data/ui_state_v18658.json, not from a permanent URL panel parameter.
    """
    try:
        # Clear stale desktop panel params when possible. Mobile links may still
        # use mobile_nav for one run only.
        if "panel" in st.query_params:
            del st.query_params["panel"]
    except Exception as exc:
        logger.warning("Could not clear the legacy panel query (%s)", type(exc).__name__)


def clear_control_center_selection(st) -> None:
    """Clear stale radio/panel state before applying a fresh navigation target."""
    for key in [
        "ai_control_center_group_v1863m",
        "ai_control_center_active_panel_v1863m",
        "ai_control_center_active_real_panel_v18598",
        "ai_control_center_group_v1863aj",
        "ai_control_center_active_panel_v1863aj",
        "ai_control_center_group_radio_v1863aj",
        "analysis_pipeline_active_stage_v1863bz",
    ]:
        try:
            st.session_state.pop(key, None)
        except Exception:
            pass
    try:
        for key in list(st.session_state.keys()):
            if str(key).startswith("ai_control_center_panel_radio_v1863aj_"):
                st.session_state.pop(key, None)
    except Exception:
        pass


def set_control_center_selection(st, *, group: str | None = None, panel: str | None = None) -> None:
    """Mirror the selection for the old workspace and its current widget keys."""
    if group is not None:
        st.session_state["ai_control_center_group_v1863m"] = group
        st.session_state["ai_control_center_group_v1863aj"] = group
    if panel is not None:
        st.session_state["ai_control_center_active_panel_v1863m"] = panel
        st.session_state["ai_control_center_active_panel_v1863aj"] = panel
        st.session_state["ai_control_center_active_real_panel_v18598"] = panel


def apply_nav_target(st, nav: str, *, remember: bool = True) -> bool:
    """Apply one canonical navigation target to all known control-center keys."""
    nav = str(nav or "").strip().lower()
    if nav == "superfund":
        st.session_state["active_nav_target_v18674c"] = "superfund"
        st.session_state["ai_control_center_last_applied_nav_v19016"] = "superfund"
        st.session_state["ai_control_center_force_nav_v18663"] = "superfund"
        st.session_state["ai_control_center_group_v1863aj"] = "Fond"
        st.session_state["ai_control_center_active_panel_v1863aj"] = "Superfond"
        if remember:
            persist_ui_state(st, nav="superfund", group="Fond", panel="Superfond")
        set_global_navigation_state(st, nav="superfund", group="Fond", panel="Superfond",
                                    tab=st.session_state.get("sf_section") or st.session_state.get("sf_saved_section", ""), subtab="")
        return True
    direct_super_portfolio = nav in {"super_portfolio", "superportfolio"}
    if direct_super_portfolio:
        nav = "market"
        st.session_state["autonomy_core_workspace_slug_v1882"] = ""
        st.session_state.pop("autonomy_core_workspace_active_slug_v19220_rc7", None)
    if nav in {"autonomous", "autonomi"}:
        nav = "autonomy"
    if nav in {"jobber", "jobs", "scheduler", "planlegger", "tidsplan"}:
        nav = "jobs"
    if nav in {"approvals", "approval", "godkjenninger", "ventende_godkjenninger", "ventende-godkjenninger"}:
        nav = "approvals"
    if nav in {"alerts", "varsler", "varsel", "operations"}:
        nav = "operations"
    if nav in {"drift", "driftssenter", "drift_center"}:
        nav = "drift_center"
    if nav in {"settings", "innstillinger", "admin", "systemstatus"}:
        nav = "system"
    if not nav:
        return False
    # v19.0.16: internal navigation can be tapped repeatedly on mobile.
    # Avoid clearing/rerendering the entire control center when the user is
    # already on the requested target. This makes moving between areas feel
    # faster and reduces Streamlit reruns from stale links/query params.
    last_nav = str(st.session_state.get("ai_control_center_last_applied_nav_v19016") or "").strip().lower()
    if (
        not direct_super_portfolio
        and last_nav == nav
        and str(st.session_state.get("ai_control_center_force_nav_v18663") or "").strip().lower() == nav
    ):
        return True
    clear_control_center_selection(st)
    st.session_state["ai_control_center_force_nav_v18663"] = nav
    st.session_state["ai_control_center_last_applied_nav_v19016"] = nav
    if nav in {"drift_center", "database_maintenance", "findings"}:
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
    elif nav == "dashboard":
        st.session_state["ai_control_center_menu_open_v1863ag"] = True
        st.session_state["ai_control_center_active_panel_v1863m"] = ""
        st.session_state["ai_control_center_active_real_panel_v18598"] = ""
        st.session_state["ai_control_center_group_v1863aj"] = ""
        st.session_state["ai_control_center_active_panel_v1863aj"] = ""
    elif nav == "analysis":
        set_control_center_selection(st, group="AI Kandidattest", panel="AI Kandidattest")
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
    elif nav == "top_picks":
        set_control_center_selection(st, group="Marked og signaler", panel="Top Picks")
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
    elif nav in {"portfolio", "reports", "jobs", "approvals", "operations", "job_schedule", "autonomous_portfolio"}:
        slug = {
            "portfolio": "learning_portfolio",
            "approvals": "learning_portfolio",
            "operations": "operations",
            "job_schedule": "orchestrator",
            "autonomous_portfolio": "autonomous_portfolio",
        }.get(nav, "reports")
        set_control_center_selection(st, group="Autonomi", panel="🧠 Autonomi – Kontrollsenter")
        st.session_state["autonomy_core_workspace_slug_v1882"] = slug
        st.session_state["mobile_nav_last_choice_v19015"] = nav
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
    elif nav in {"paper", "paper_trading", "papertrading"}:
        nav = "paper_trading"
        set_control_center_selection(st, group="Testing og portefolje", panel="Paper Trading og kontroll")
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
    elif nav in {"market", "quality_valuation"}:
        set_control_center_selection(st, group="Marked og signaler")
        market_panel = "🌍 Super Portfolio" if direct_super_portfolio else "🔍 Marked – Market Scanner"
        set_control_center_selection(st, panel=market_panel)
        if nav == "quality_valuation":
            st.session_state["market_room_view_v1863cb"] = "Kvalitet og prising"
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
    elif nav == "alpha_radar":
        panel = "📡 Marked – Alpha Radar"
        st.session_state["ai_control_center_group_v1863aj"] = "Marked og signaler"
        st.session_state["ai_control_center_active_panel_v1863aj"] = panel
        st.session_state["ai_control_center_active_real_panel_v18598"] = panel
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
    elif nav == "long_engine":
        set_control_center_selection(st, group="Long Engine", panel="Long Engine")
        st.session_state["ai_control_center_group_radio_v1863aj"] = "Long Engine (1)"
        st.session_state["ai_control_center_panel_radio_v1863aj_Long Engine"] = "Long Engine"
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
    elif nav == "ai":
        set_control_center_selection(st, group="Analyse og prognose")
        st.session_state["ai_control_center_menu_open_v1863ag"] = True
    elif nav == "autonomy":
        set_control_center_selection(st, group="Autonomi", panel="🧠 Autonomi – Kontrollsenter")
        st.session_state["ai_control_center_group_radio_v1863aj"] = "Autonomi (1)"
        st.session_state["ai_control_center_panel_radio_v1863aj_Autonomi"] = "🧠 Autonomi – Kontrollsenter"
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
    elif nav in {"fx_alerts", "currency_alerts", "valutavarsler"}:
        nav = "fx_alerts"
        set_control_center_selection(st, group="Marked og signaler", panel="💱 Valutavarsler")
        st.session_state["ai_control_center_route_lock_v19220_rc6"] = {
            "nav": "fx_alerts", "group": "Marked og signaler", "panel": "💱 Valutavarsler"
        }
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
    elif nav == "control_center":
        # Generic control-center deep link. URL group/panel are applied by the
        # bootstrap immediately after this canonical top-level target.
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
    elif nav == "system":
        set_control_center_selection(st, group="System", panel="System/admin")
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
    else:
        return False
    st.session_state["active_nav_target_v18674c"] = nav
    active_group = str(st.session_state.get("ai_control_center_group_v1863aj") or "")
    active_panel = str(st.session_state.get("ai_control_center_active_panel_v1863aj") or "")
    if active_group and active_panel:
        st.session_state["ai_control_center_route_lock_v19220_rc6"] = {"nav":nav,"group":active_group,"panel":active_panel}
    if remember:
        persist_ui_state(st, nav=nav, group=active_group, panel=active_panel)
    set_global_navigation_state(st, nav=nav, group=active_group, panel=active_panel, tab="")
    return True


def restore_navigation(st) -> None:
    """Apply one-time mobile/file navigation without locking the UI.

    v18.6.61: Only mobile_nav from URL is treated as a fresh navigation event.
    The old panel query param is ignored because it forced the same workspace
    on every rerun. File state is loaded once per session so refresh/new login
    can restore the last page, but later button clicks/Lukk oppgave are not
    overwritten.
    """
    params = _plain_query_params(st)

    # A fresh mobile tap must win over stale refresh state.
    mobile_nav = (params.get("mobile_nav") or "").strip().lower()
    if mobile_nav:
        st.session_state["persistent_nav_bootstrap_done_v18661"] = True
        apply_nav_target(st, mobile_nav)
        try:
            if "mobile_nav" in st.query_params:
                del st.query_params["mobile_nav"]
            if "panel" in st.query_params:
                del st.query_params["panel"]
        except Exception:
            pass
        return

    # v18.6.74c: Deep-link/browser-refresh state has priority over the
    # fallback file. This prevents F5 from sending the user back to the start
    # page when the URL already carries aa_group/aa_panel/aa_tab.
    url_state_v18674c = get_global_navigation_state(st)
    has_url_state_v18674c = any(url_state_v18674c.get(k) for k in ("nav", "group", "panel", "tab", "subtab"))
    if has_url_state_v18674c and not st.session_state.get("persistent_nav_bootstrap_done_v18661"):
        st.session_state["persistent_nav_bootstrap_done_v18661"] = True
        nav_from_url = str(url_state_v18674c.get("nav") or "").strip().lower()
        applied = False
        if is_supported_deep_link_nav(nav_from_url):
            applied = apply_nav_target(st, nav_from_url, remember=False)
        group_from_url = str(url_state_v18674c.get("group") or "").strip()
        panel_from_url = str(url_state_v18674c.get("panel") or "").strip()
        tab_from_url = str(url_state_v18674c.get("tab") or "").strip()
        subtab_from_url = str(url_state_v18674c.get("subtab") or "").strip()
        if group_from_url:
            set_control_center_selection(st, group=group_from_url)
        if panel_from_url:
            set_control_center_selection(st, panel=panel_from_url)
            st.session_state["ai_control_center_menu_open_v1863ag"] = False
        apply_route_tab_to_session_state_v19220_rc7(
            st.session_state,
            nav=nav_from_url,
            panel=panel_from_url,
            tab=tab_from_url,
            subtab=subtab_from_url,
        )
        if applied:
            persist_ui_state(st)
        return

    if st.session_state.get("persistent_nav_bootstrap_done_v18661"):
        return
    st.session_state["persistent_nav_bootstrap_done_v18661"] = True
    saved = load_ui_state(st)
    saved = normalize_navigation_values(
        saved.get("nav"), saved.get("group"), saved.get("panel"), saved.get("tab"), saved.get("subtab")
    )
    nav = str(saved.get("nav") or "").strip().lower()
    if nav:
        apply_nav_target(st, nav, remember=False)
        saved_panel = str(saved.get("panel") or "").strip()
        saved_group = str(saved.get("group") or "").strip()
        if saved_panel:
            try:
                if saved_group:
                    set_control_center_selection(st, group=saved_group)
                set_control_center_selection(st, panel=saved_panel)
                st.session_state["ai_control_center_menu_open_v1863ag"] = False
                saved_tab = str(saved.get("tab") or "").strip()
                saved_subtab = str(saved.get("subtab") or "").strip()
                apply_route_tab_to_session_state_v19220_rc7(
                    st.session_state,
                    nav=nav,
                    panel=saved_panel,
                    tab=saved_tab,
                    subtab=saved_subtab,
                )
                set_global_navigation_state(st, nav=nav, group=saved_group, panel=saved_panel, tab=saved_tab, subtab=saved_subtab)
            except Exception:
                pass
        try:
            if "panel" in st.query_params:
                del st.query_params["panel"]
        except Exception:
            pass


def _clear_sidebar_navigation(st) -> None:
    """Clear stale control-center selection keys before a fresh sidebar click.

    v18.6.63: previous versions left Long Engine radio/session keys alive.
    Then every menu click reacted, but the control center snapped back to Long.
    """
    clear_control_center_selection(st)
    try:
        if "panel" in st.query_params:
            del st.query_params["panel"]
        if "mobile_nav" in st.query_params:
            del st.query_params["mobile_nav"]
        for k in ("aa_nav", "aa_group", "aa_panel", "aa_tab", "aa_subtab"):
            if k in st.query_params:
                del st.query_params[k]
    except Exception:
        pass


def apply_sidebar_navigation(st, nav: str) -> None:
    """Single real navigation path for desktop sidebar buttons.

    v18.6.63: menu click is the source of truth. Stale Long Engine state is
    cleared first so saved UI-state cannot override Dashboard/Analyse/Top Picks.
    """
    nav = str(nav or "").strip().lower()
    _clear_sidebar_navigation(st)
    st.session_state["ai_control_center_force_nav_v18663"] = nav
    # RC4: every explicit sidebar click becomes the canonical active page.
    # This prevents Driftssenter's previous active target from winning after a menu click.
    st.session_state["active_nav_target_v18674c"] = nav
    st.session_state["navigation_user_revision_v19143"] = int(st.session_state.get("navigation_user_revision_v19143", 0) or 0) + 1
    st.session_state["navigation_last_source_v19143"] = "USER"
    if nav == "dashboard":
        st.session_state["ai_control_center_menu_open_v1863ag"] = True
    elif nav == "analysis":
        set_control_center_selection(st, group="AI Kandidattest", panel="AI Kandidattest")
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
    elif nav in {"super_portfolio", "superportfolio"}:
        nav = "market"
        st.session_state["active_nav_target_v18674c"] = "market"
        st.session_state["ai_control_center_force_nav_v18663"] = "market"
        st.session_state["autonomy_core_workspace_slug_v1882"] = ""
        set_control_center_selection(st, group="Marked og signaler", panel="🌍 Super Portfolio")
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
    elif nav == "top_picks":
        set_control_center_selection(st, group="Marked og signaler", panel="Top Picks")
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
    elif nav in {"drift", "driftssenter", "drift_center"}:
        nav = "drift_center"
        st.session_state["active_nav_target_v18674c"] = "drift_center"
        st.session_state["ai_control_center_force_nav_v18663"] = "drift_center"
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
    elif nav in {"portfolio", "reports", "jobs", "approvals", "operations"}:
        if nav in {"portfolio", "approvals"}:
            slug = "learning_portfolio"
        elif nav == "operations":
            slug = "operations"
        else:
            slug = "reports"
        set_control_center_selection(st, group="Autonomi", panel="🧠 Autonomi – Kontrollsenter")
        st.session_state["autonomy_core_workspace_slug_v1882"] = slug
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
    elif nav == "long_engine":
        set_control_center_selection(st, group="Long Engine", panel="Long Engine")
        st.session_state["ai_control_center_group_radio_v1863aj"] = "Long Engine (1)"
        st.session_state["ai_control_center_panel_radio_v1863aj_Long Engine"] = "Long Engine"
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
    elif nav == "ai":
        set_control_center_selection(st, group="Analyse og prognose")
        st.session_state["ai_control_center_menu_open_v1863ag"] = True
    elif nav in {"paper", "paper_trading", "papertrading"}:
        nav = "paper_trading"
        set_control_center_selection(st, group="Testing og portefolje", panel="Paper Trading og kontroll")
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
    elif nav in {"autonomy", "autonomous", "autonomi"}:
        nav = "autonomy"
        set_control_center_selection(st, group="Autonomi", panel="🧠 Autonomi – Kontrollsenter")
        st.session_state["ai_control_center_group_radio_v1863aj"] = "Autonomi (1)"
        st.session_state["ai_control_center_panel_radio_v1863aj_Autonomi"] = "🧠 Autonomi – Kontrollsenter"
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
    elif nav in {"fx_alerts", "currency_alerts", "valutavarsler"}:
        nav = "fx_alerts"
        set_control_center_selection(st, group="Marked og signaler", panel="💱 Valutavarsler")
        st.session_state["ai_control_center_route_lock_v19220_rc6"] = {
            "nav": "fx_alerts", "group": "Marked og signaler", "panel": "💱 Valutavarsler"
        }
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
    elif nav == "system":
        set_control_center_selection(st, group="System", panel="System/admin")
        st.session_state["ai_control_center_menu_open_v1863ag"] = False
    sidebar_group_panel_v18674c = {
        "dashboard": ("", ""),
        "analysis": ("AI Kandidattest", "AI Kandidattest"),
        "top_picks": ("Marked og signaler", "Top Picks"),
        "market": ("Marked og signaler", str(st.session_state.get("ai_control_center_active_panel_v1863aj") or "🔍 Marked – Market Scanner")),
        "super_portfolio": ("Marked og signaler", "🌍 Super Portfolio"),
        "long_engine": ("Long Engine", "Long Engine"),
        "ai": ("Analyse og prognose", ""),
        "paper_trading": ("Testing og portefolje", "Paper Trading og kontroll"),
        "autonomy": ("Autonomi", "🧠 Autonomi – Kontrollsenter"),
        "fx_alerts": ("Marked og signaler", "💱 Valutavarsler"),
        "portfolio": ("Autonomi", "🧠 Autonomi – Kontrollsenter"),
        "reports": ("Autonomi", "🧠 Autonomi – Kontrollsenter"),
        "jobs": ("Autonomi", "🧠 Autonomi – Kontrollsenter"),
        "approvals": ("Autonomi", "🧠 Autonomi – Kontrollsenter"),
        "operations": ("Autonomi", "🧠 Autonomi – Kontrollsenter"),
        "drift_center": ("", ""),
        "system": ("System", "System/admin"),
    }
    q_group, q_panel = sidebar_group_panel_v18674c.get(nav, ("", ""))
    if q_group and q_panel:
        st.session_state["ai_control_center_route_lock_v19220_rc6"] = {"nav":nav,"group":q_group,"panel":q_panel}
    set_global_navigation_state(st, nav=nav, group=q_group, panel=q_panel, tab="", subtab="")
    persist_ui_state(st, nav)
    try:
        st.rerun()
    except Exception:
        pass
