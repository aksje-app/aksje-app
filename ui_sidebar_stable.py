"""Stable sidebar renderer for AI Aksje Analyzer Pro.

v18.6.42 goal:
- One source of truth for sidebar structure.
- Avoid fragmented inline sidebar HTML in app.py.
- Keep desktop readable and prevent mobile drawer from blocking the app.
"""
from __future__ import annotations

from urllib.parse import urlencode

from navigation_state import (
    _plain_query_params,
    apply_sidebar_navigation as _sidebar_nav_set_v18650,
)

# Compatibility anchors retained for older route-integrity checks while v19.0.22
# renders navigation from daily_user_experience.py.
LEGACY_ROUTE_ANCHORS_V19022 = (
    ("🤖 AI", "ai"),
    ("🧾 Paper Trading", "paper_trading"),
    ("🧠 Autonomi", "autonomy"),
    ("💱 Valutavarsler", "fx_alerts"),
)
# Legacy branch contract: nav in {"portfolio", "reports"}




MARKET_CATEGORY_STYLE = """
        <style>
        .market-category-card {
            background: rgba(15,23,42,0.72);
            border: 1px solid rgba(148,163,184,0.22);
            border-radius: 12px;
            padding: 9px 10px;
            margin: 8px 0 10px 0;
        }
        .market-category-title {
            color: #f8fafc;
            font-weight: 950;
            font-size: 0.88rem;
            margin-bottom: 3px;
        }
        .market-category-sub {
            color: #94a3b8;
            font-weight: 650;
            font-size: 0.70rem;
            line-height: 1.2;
        }
        </style>"""


def _sidebar_nav_href_v18659(st, nav: str) -> str:
    """Real href fallback for desktop nav.

    v18.6.59: Streamlit buttons can be blocked by persistent query state on
    some sessions. These links make every sidebar item navigate by URL first,
    using the same panel parameter that the app already applies on startup.
    """
    params = _plain_query_params(st)
    for sensitive_key in ("remember_token", "remember_bootstrap"):
        params.pop(sensitive_key, None)
    params.pop("mobile_nav", None)
    params["panel"] = str(nav or "")
    return "?" + urlencode(params)


def _sidebar_nav_links_v18659(st) -> None:
    legacy_items = [
        ("🏠", "Dashboard", "dashboard"),
        ("📈", "Analyse", "analysis"),
        ("🎯", "Top Picks", "top_picks"),
        ("🚀", "Long Engine", "long_engine"),
        ("🤖", "AI", "ai"),
        ("🧾", "Paper Trading", "paper_trading"),
        ("🧠", "Autonomi", "autonomy"),
        ("💱", "Valutavarsler", "fx_alerts"),
        ("⚙️", "System", "system"),
    ]
    try:
        from autonomi_core.configuration.application_centered import application_centered_enabled, application_navigation
        items = list(application_navigation()) if application_centered_enabled() else legacy_items
    except Exception:
        items = legacy_items
    current = ""
    try:
        current = str(st.query_params.get("panel", "") or "").lower()
    except Exception:
        current = ""
    html = ["<div class='sidebar2026-nav-links-v18659'>"]
    for icon, label, nav in items:
        active = " active" if current == nav else ""
        href = _sidebar_nav_href_v18659(st, nav)
        html.append(
            f"<a class='sidebar2026-nav-link-v18659{active}' href='{href}' target='_self' "
            f"title='{label}'><span class='nav-ico'>{icon}</span><span class='nav-label'>{label}</span></a>"
        )
    html.append("</div>")
    st.sidebar.markdown("".join(html), unsafe_allow_html=True)

def _sidebar_nav_button_v18650(st, label: str, nav: str, key: str) -> None:
    if st.sidebar.button(label, key=key, width="stretch"):
        _sidebar_nav_set_v18650(st, nav)


def _render_daily_mode_selector_v19022(st, current_user) -> str:
    """Render and persist the global Simple/Advanced mode per user."""
    try:
        from daily_user_experience import ADVANCED_MODE, SIMPLE_MODE, get_user_mode, set_user_mode
        from settings_store import load_settings, save_settings
        settings = load_settings()
        current = get_user_mode(settings, current_user)
        options = [SIMPLE_MODE, ADVANCED_MODE]
        selected = st.sidebar.radio(
            "Visning",
            options,
            index=options.index(current),
            horizontal=True,
            key="global_ui_experience_mode_v19022",
            help="Enkel viser den daglige arbeidsflyten. Avansert viser alle spesialistpaneler.",
        )
        st.session_state["ui_experience_mode_v19022"] = selected
        if selected != current:
            save_settings(set_user_mode(settings, current_user, selected))
            st.session_state["ui_experience_mode_v19022"] = selected
        return selected
    except Exception:
        st.session_state["ui_experience_mode_v19022"] = "Enkel"
        return "Enkel"


def render_stable_sidebar_v18641(st, current_user, render_user_admin):
    """Render real clickable sidebar navigation and return drift visibility.

    v18.6.50 rebuild: the old HTML nav cards looked clickable, but were dead.
    This version uses real Streamlit buttons for desktop navigation.
    """
    st.sidebar.markdown(_SIDEBAR_CSS_V18641, unsafe_allow_html=True)

    st.sidebar.markdown("<div class='sidebar-section-title'>Navigasjon</div>", unsafe_allow_html=True)
    mode = _render_daily_mode_selector_v19022(st, current_user)
    from ui_library.shell import MAIN_ROUTES, navigate_to, use_v2_shell

    if use_v2_shell():
        for item in MAIN_ROUTES:
            st.sidebar.button(
                f"{item.icon} {item.label}",
                key=f"sidebar_nav_v19022_{item.target}",
                width="stretch",
                on_click=navigate_to,
                args=(st, item.target),
            )
    else:
        try:
            from daily_user_experience import navigation_for_mode
            navigation = navigation_for_mode(mode)
        except Exception:
            navigation = {"primary": (("🏠", "Oversikt", "dashboard"), ("📈", "Analyse", "analysis")), "more": ()}

        for _icon, _label, _nav in navigation.get("primary", ()):
            _sidebar_nav_button_v18650(st, f"{_icon} {_label}", _nav, f"sidebar_nav_v19022_{_nav}")
        more_items = tuple(navigation.get("more", ()) or ())
        if more_items:
            with st.sidebar.expander("☰ Mer", expanded=False):
                for _icon, _label, _nav in more_items:
                    if st.button(f"{_icon} {_label}", key=f"sidebar_more_v19022_{_nav}_{_label}", width="stretch"):
                        _sidebar_nav_set_v18650(st, _nav)

    st.sidebar.markdown("<div class='sidebar-section-title sidebar-section-title-account'>Konto</div>", unsafe_allow_html=True)
    render_user_admin(current_user)

    return bool(st.session_state.get("show_drift_controls_v18647", False))

_SIDEBAR_CSS_V18641 = """
<style>
/* v18.6.46 stable sidebar: desktop full menu, mobile bottom rail. */
html body section[data-testid="stSidebar"] {
  width: 224px !important;
  min-width: 224px !important;
  max-width: 224px !important;
  overflow-x: hidden !important;
  overflow-y: auto !important;
  border-right: 1px solid rgba(56,189,248,.20) !important;
}
html body section[data-testid="stSidebar"] > div:first-child {
  padding: .70rem .70rem !important;
}
html body section[data-testid="stSidebar"] .sidebar-section-title {
  display: block !important;
  font-size: .69rem !important;
  line-height: 1.05 !important;
  letter-spacing: .12em !important;
  text-align: left !important;
  margin: .62rem .18rem .38rem .18rem !important;
  color: #bfdbfe !important;
  text-transform: uppercase !important;
  font-weight: 950 !important;
  white-space: nowrap !important;
}
html body section[data-testid="stSidebar"] .sidebar-section-title:first-of-type { margin-top: .15rem !important; }
html body section[data-testid="stSidebar"] .sidebar2026-nav {
  display: flex !important;
  flex-direction: column !important;
  gap: .38rem !important;
  margin-bottom: .72rem !important;
}
html body section[data-testid="stSidebar"] .sidebar2026-nav-item {
  display: grid !important;
  grid-template-columns: 32px minmax(0, 1fr) !important;
  align-items: center !important;
  gap: .46rem !important;
  min-height: 40px !important;
  padding: .34rem .48rem !important;
  border-radius: 15px !important;
  background: linear-gradient(180deg, rgba(14,56,90,.92), rgba(8,30,55,.92)) !important;
  border: 1px solid rgba(96,165,250,.32) !important;
  box-shadow: inset 0 0 0 1px rgba(255,255,255,.04), 0 8px 18px rgba(0,0,0,.18) !important;
}
html body section[data-testid="stSidebar"] .sidebar2026-nav-item b {
  display: inline-flex !important;
  align-items: center !important;
  justify-content: center !important;
  width: 30px !important;
  height: 30px !important;
  border-radius: 10px !important;
  background: rgba(14,116,144,.45) !important;
  font-size: 1.05rem !important;
}
html body section[data-testid="stSidebar"] .sidebar2026-nav-item span {
  display: block !important;
  min-width: 0 !important;
  color: #f8fafc !important;
  font-size: .88rem !important;
  font-weight: 900 !important;
  line-height: 1.05 !important;
  white-space: nowrap !important;
  overflow: visible !important;
  text-overflow: clip !important;
}
html body section[data-testid="stSidebar"] .auth-sidebar-card {
  padding: .56rem .56rem !important;
  margin: 0 0 .48rem 0 !important;
  border-radius: 16px !important;
  background: rgba(15,23,42,.64) !important;
  border: 1px solid rgba(148,163,184,.24) !important;
}
html body section[data-testid="stSidebar"] .auth-sidebar-title { font-size: .76rem !important; margin-bottom: .20rem !important; }
html body section[data-testid="stSidebar"] .auth-sidebar-user { font-size: .88rem !important; line-height: 1.18 !important; text-align: left !important; }
html body section[data-testid="stSidebar"] .auth-sidebar-user span { font-size: .70rem !important; color: #93c5fd !important; }
html body section[data-testid="stSidebar"] .auth-remember-chip {
  display: inline-flex !important;
  width: auto !important;
  max-width: 100% !important;
  margin-top: .36rem !important;
  padding: .20rem .40rem !important;
  border-radius: 999px !important;
  font-size: .66rem !important;
  white-space: nowrap !important;
}
html body section[data-testid="stSidebar"] div[data-testid="stButton"] > button {
  min-height: 40px !important;
  width: 100% !important;
  justify-content: flex-start !important;
  padding: .34rem .46rem !important;
  border-radius: 15px !important;
  font-size: .80rem !important;
  font-weight: 900 !important;
  line-height: 1.05 !important;
  color: #f8fafc !important;
  white-space: nowrap !important;
  overflow: hidden !important;
  text-overflow: ellipsis !important;
  background: linear-gradient(180deg, rgba(14,56,90,.92), rgba(8,30,55,.92)) !important;
  border: 1px solid rgba(96,165,250,.32) !important;
  box-shadow: inset 0 0 0 1px rgba(255,255,255,.04), 0 8px 18px rgba(0,0,0,.18) !important;
}
html body section[data-testid="stSidebar"] div[data-testid="stExpander"] details {
  margin-top: .20rem !important;
  border-radius: 16px !important;
  overflow: hidden !important;
}
html body section[data-testid="stSidebar"] div[data-testid="stExpander"] summary {
  min-height: 34px !important;
  padding: .12rem .22rem !important;
  white-space: nowrap !important;
  overflow: hidden !important;
  text-overflow: clip !important;
}
html body section[data-testid="stSidebar"] div[data-testid="stExpander"] summary * {
  font-size: .76rem !important;
  line-height: 1.0 !important;
  white-space: nowrap !important;
  overflow: visible !important;
  text-overflow: clip !important;
}
/* v18.6.46: Admin/Drift labels must not be cut to Adr/Dri. */
html body section[data-testid="stSidebar"] div[data-testid="stExpander"] summary p {
  font-size: .78rem !important;
  max-width: 100% !important;
  white-space: nowrap !important;
  overflow: visible !important;
}
html body section[data-testid="stSidebar"] div[data-testid="stExpander"] summary svg {
  width: 13px !important;
  min-width: 13px !important;
}
/* Do not let Streamlit collapse buttons trap the layout. */
html body [data-testid="stSidebarCollapsedControl"],
html body [data-testid="collapsedControl"],
html body button[title*="sidebar" i],
html body button[aria-label*="sidebar" i] {
  display: none !important;
  pointer-events: none !important;
}
@media (max-width: 760px) {
  /* v18.6.42: mobile must never be trapped behind a wide drawer.
     Sidebar becomes a bottom navigation rail and leaves the main window visible. */
  html body section[data-testid="stSidebar"] {
    position: fixed !important;
    left: 0 !important;
    right: 0 !important;
    bottom: 0 !important;
    top: auto !important;
    width: 100vw !important;
    min-width: 100vw !important;
    max-width: 100vw !important;
    height: 68px !important;
    min-height: 68px !important;
    max-height: 68px !important;
    transform: none !important;
    visibility: visible !important;
    opacity: 1 !important;
    z-index: 9999 !important;
    overflow: hidden !important;
    border-right: 0 !important;
    border-top: 1px solid rgba(56,189,248,.35) !important;
    background: rgba(2,6,23,.96) !important;
    box-shadow: 0 -10px 30px rgba(0,0,0,.38) !important;
  }
  html body section[data-testid="stSidebar"] > div:first-child {
    padding: .30rem .42rem !important;
    width: 100vw !important;
    min-width: 100vw !important;
    max-width: 100vw !important;
    height: 68px !important;
    overflow: hidden !important;
  }
  html body section[data-testid="stSidebar"] .sidebar-section-title,
  html body section[data-testid="stSidebar"] .sidebar-section-title-account,
  html body section[data-testid="stSidebar"] .sidebar-section-title-advanced,
  html body section[data-testid="stSidebar"] .auth-sidebar-card,
  html body section[data-testid="stSidebar"] div[data-testid="stExpander"],
  html body section[data-testid="stSidebar"] div[data-testid="stCheckbox"],
  html body section[data-testid="stSidebar"] div[data-testid="stButton"] {
    display: none !important;
  }
  html body section[data-testid="stSidebar"] .sidebar2026-nav {
    display: grid !important;
    grid-template-columns: repeat(6, minmax(0, 1fr)) !important;
    gap: .26rem !important;
    width: calc(100vw - .84rem) !important;
    margin: 0 !important;
    align-items: center !important;
  }
  html body section[data-testid="stSidebar"] .sidebar2026-nav-item {
    width: auto !important;
    min-width: 0 !important;
    height: 56px !important;
    min-height: 56px !important;
    max-height: 56px !important;
    padding: .20rem .12rem !important;
    display: flex !important;
    flex-direction: column !important;
    align-items: center !important;
    justify-content: center !important;
    gap: .12rem !important;
    border-radius: 14px !important;
    margin: 0 !important;
    grid-template-columns: none !important;
  }
  html body section[data-testid="stSidebar"] .sidebar2026-nav-item b {
    width: 24px !important;
    height: 24px !important;
    font-size: .98rem !important;
  }
  html body section[data-testid="stSidebar"] .sidebar2026-nav-item span {
    display: block !important;
    font-size: .58rem !important;
    line-height: 1 !important;
    max-width: 100% !important;
    overflow: hidden !important;
    text-overflow: ellipsis !important;
    white-space: nowrap !important;
  }
  html body .stApp .block-container {
    padding-left: .42rem !important;
    padding-right: .42rem !important;
    padding-bottom: 5.2rem !important;
    max-width: 100% !important;
  }
  html body .stApp { overflow-x: hidden !important; }
}

/* v18.6.46 final desktop sidebar override: keep advanced labels readable. */
@media (min-width: 761px) {
  html body section[data-testid="stSidebar"] {
    width: 224px !important; min-width: 224px !important; max-width: 224px !important;
  }
  html body section[data-testid="stSidebar"] div[data-testid="stExpander"] summary {
    display: flex !important; align-items: center !important; gap: .20rem !important;
  }
}

html body section[data-testid="stSidebar"] .sidebar2026-nav-links-v18659 {
  display: flex !important;
  flex-direction: column !important;
  gap: .38rem !important;
  margin-bottom: .72rem !important;
}
html body section[data-testid="stSidebar"] .sidebar2026-nav-link-v18659 {
  display: grid !important;
  grid-template-columns: 30px minmax(0, 1fr) !important;
  align-items: center !important;
  gap: .42rem !important;
  min-height: 40px !important;
  padding: .34rem .48rem !important;
  border-radius: 15px !important;
  text-decoration: none !important;
  color: #f8fafc !important;
  background: linear-gradient(180deg, rgba(14,56,90,.92), rgba(8,30,55,.92)) !important;
  border: 1px solid rgba(96,165,250,.32) !important;
  box-shadow: inset 0 0 0 1px rgba(255,255,255,.04), 0 8px 18px rgba(0,0,0,.18) !important;
  cursor: pointer !important;
  pointer-events: auto !important;
}
html body section[data-testid="stSidebar"] .sidebar2026-nav-link-v18659:hover,
html body section[data-testid="stSidebar"] .sidebar2026-nav-link-v18659.active {
  border-color: rgba(56,189,248,.68) !important;
  background: linear-gradient(180deg, rgba(14,116,144,.82), rgba(8,47,73,.94)) !important;
}
html body section[data-testid="stSidebar"] .sidebar2026-nav-link-v18659 .nav-ico {
  display: inline-flex !important;
  align-items: center !important;
  justify-content: center !important;
  width: 28px !important;
  height: 28px !important;
  border-radius: 10px !important;
  background: rgba(14,116,144,.45) !important;
  font-size: 1.0rem !important;
}
html body section[data-testid="stSidebar"] .sidebar2026-nav-link-v18659 .nav-label {
  display: block !important;
  min-width: 0 !important;
  font-size: .86rem !important;
  font-weight: 950 !important;
  line-height: 1.05 !important;
  white-space: nowrap !important;
  overflow: visible !important;
}
/* v19.16.6: Keep the simple-mode More control readable at narrow desktop widths. */
html body section[data-testid="stSidebar"] [data-testid="stExpander"] summary {
  min-width: 184px !important;
  width: 100% !important;
  overflow: visible !important;
}
html body section[data-testid="stSidebar"] [data-testid="stExpander"] summary p,
html body section[data-testid="stSidebar"] [data-testid="stExpander"] summary span {
  white-space: nowrap !important;
  overflow: visible !important;
  text-overflow: clip !important;
  opacity: 1 !important;
}

</style>
"""


_RC16_FINAL_SIDEBAR_LOCK_CSS = """
<style>
/* v19.22.0 RC16.4: one visual contract for the sidebar before, during and
   after Streamlit finishes rendering. The widget DOM may change, but every
   visible menu surface keeps the same dimensions, spacing and card styling. */
@media (min-width: 761px) {
  html body .stApp section[data-testid="stSidebar"],
  html body section[data-testid="stSidebar"] {
    width: 224px !important;
    min-width: 224px !important;
    max-width: 224px !important;
    transform: none !important;
    overflow-x: hidden !important;
    overflow-y: auto !important;
    opacity: 1 !important;
    filter: none !important;
    background: linear-gradient(180deg, rgba(2,20,38,.99), rgba(2,12,27,.99)) !important;
    border-right: 1px solid rgba(56,189,248,.24) !important;
    box-shadow: 10px 0 30px rgba(0,0,0,.24) !important;
  }
  html body section[data-testid="stSidebar"] > div:first-child,
  html body section[data-testid="stSidebar"] [data-testid="stSidebarContent"] {
    width: 224px !important;
    min-width: 224px !important;
    max-width: 224px !important;
    padding: .70rem !important;
    background: transparent !important;
  }

  /* Loading placeholders, completed Streamlit buttons and HTML nav cards use
     the exact same card geometry and finish. */
  html body section[data-testid="stSidebar"] .sidebar2026-nav-item,
  html body section[data-testid="stSidebar"] .sidebar2026-nav-link-v18659,
  html body section[data-testid="stSidebar"] div[data-testid="stButton"] > button,
  html body section[data-testid="stSidebar"] div[data-testid="stFormSubmitButton"] > button {
    width: 100% !important;
    max-width: 100% !important;
    min-height: 40px !important;
    height: 40px !important;
    margin: 0 !important;
    padding: .34rem .48rem !important;
    display: flex !important;
    align-items: center !important;
    justify-content: flex-start !important;
    gap: .46rem !important;
    border-radius: 15px !important;
    color: #f8fafc !important;
    background: linear-gradient(180deg, rgba(14,56,90,.96), rgba(8,30,55,.96)) !important;
    border: 1px solid rgba(96,165,250,.36) !important;
    box-shadow: inset 0 0 0 1px rgba(255,255,255,.04), 0 8px 18px rgba(0,0,0,.18) !important;
    font-size: .84rem !important;
    font-weight: 900 !important;
    line-height: 1.05 !important;
    white-space: nowrap !important;
    overflow: hidden !important;
    text-overflow: ellipsis !important;
    opacity: 1 !important;
    filter: none !important;
    transition: border-color .12s ease, background .12s ease, transform .12s ease !important;
  }
  html body section[data-testid="stSidebar"] .sidebar2026-nav-item:hover,
  html body section[data-testid="stSidebar"] .sidebar2026-nav-link-v18659:hover,
  html body section[data-testid="stSidebar"] .sidebar2026-nav-link-v18659.active,
  html body section[data-testid="stSidebar"] div[data-testid="stButton"] > button:hover,
  html body section[data-testid="stSidebar"] div[data-testid="stButton"] > button:focus-visible {
    border-color: rgba(56,189,248,.70) !important;
    background: linear-gradient(180deg, rgba(14,116,144,.84), rgba(8,47,73,.96)) !important;
    transform: translateY(-1px) !important;
  }
  html body section[data-testid="stSidebar"] div[data-testid="stButton"] > button p,
  html body section[data-testid="stSidebar"] div[data-testid="stButton"] > button span,
  html body section[data-testid="stSidebar"] div[data-testid="stFormSubmitButton"] > button p,
  html body section[data-testid="stSidebar"] div[data-testid="stFormSubmitButton"] > button span,
  html body section[data-testid="stSidebar"] .sidebar2026-nav-link-v18659 .nav-label {
    margin: 0 !important;
    color: #f8fafc !important;
    font-size: .84rem !important;
    font-weight: 900 !important;
    line-height: 1.05 !important;
    white-space: nowrap !important;
    overflow: hidden !important;
    text-overflow: ellipsis !important;
    opacity: 1 !important;
  }
  html body section[data-testid="stSidebar"] div[data-testid="stButton"],
  html body section[data-testid="stSidebar"] .element-container:has(> div[data-testid="stButton"]) {
    width: 100% !important;
    margin: 0 0 .38rem 0 !important;
  }
  html body section[data-testid="stSidebar"] .sidebar-section-title {
    display: block !important;
    color: #bfdbfe !important;
    font-size: .69rem !important;
    line-height: 1.05 !important;
    letter-spacing: .12em !important;
    text-align: left !important;
    text-transform: uppercase !important;
    font-weight: 950 !important;
    margin: .62rem .18rem .38rem !important;
    white-space: nowrap !important;
    opacity: 1 !important;
  }
  html body section[data-testid="stSidebar"] .auth-sidebar-card {
    width: 100% !important;
    max-width: 100% !important;
    padding: .58rem !important;
    margin: 0 0 .48rem !important;
    border-radius: 16px !important;
    background: rgba(15,23,42,.72) !important;
    border: 1px solid rgba(148,163,184,.24) !important;
  }
  html body section[data-testid="stSidebar"] [data-testid="stExpander"] summary {
    min-width: 0 !important;
    width: 100% !important;
    min-height: 40px !important;
    border-radius: 15px !important;
  }
}
/* Reruns and completed loading must never dim, shrink or restyle the shell. */
html body .stApp [data-stale="true"],
html body .stApp[data-stale="true"],
html body [data-testid="stAppViewContainer"][data-stale="true"],
html body section[data-testid="stSidebar"] [aria-busy="true"],
html body section[data-testid="stSidebar"] [aria-busy="false"] {
  opacity: 1 !important;
  filter: none !important;
}
</style>
"""


def inject_rc16_final_sidebar_lock(st) -> None:
    """Inject the final sidebar and fragment-stale cascade after legacy CSS."""
    st.markdown(_RC16_FINAL_SIDEBAR_LOCK_CSS, unsafe_allow_html=True)
