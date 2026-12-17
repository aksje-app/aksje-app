"""Late style overrides for the app shell and mobile navigation."""

import streamlit as st


GLOBAL_UPDATE_ACTION_STYLE = """
        <style>
        html body .stApp .v1863g-global-action-card {
            display:block !important;
            clear:both !important;
            width:100% !important;
            max-width:100% !important;
            margin:.42rem 0 .58rem 0 !important;
            padding:.72rem .88rem !important;
            border:1px solid rgba(125,211,252,.46) !important;
            border-left:5px solid #38d5ff !important;
            border-radius:12px !important;
            background:linear-gradient(180deg,rgba(8,47,73,.74),rgba(8,20,42,.72)) !important;
            color:#e0f2fe !important;
            overflow:visible !important;
        }
        html body .stApp .v1863g-global-action-title {
            color:#f8fafc !important;
            -webkit-text-fill-color:#f8fafc !important;
            font-size:1rem !important;
            font-weight:1000 !important;
            line-height:1.18 !important;
            margin-bottom:.20rem !important;
        }
        html body .stApp .v1863g-global-action-sub {
            color:#cbd5e1 !important;
            -webkit-text-fill-color:#cbd5e1 !important;
            font-size:.84rem !important;
            font-weight:820 !important;
            line-height:1.28 !important;
        }
        html body .stApp div[data-testid="stForm"]:has(button[kind="primary"]) {
            clear:both !important;
            width:100% !important;
            max-width:100% !important;
            overflow:visible !important;
            margin:.20rem 0 .72rem 0 !important;
        }
        html body .stApp div[data-testid="stFormSubmitButton"] > button[kind="primary"] {
            min-height:34px !important;
            width:auto !important;
            max-width:280px !important;
            border-radius:8px !important;
            font-size:.86rem !important;
            font-weight:900 !important;
            white-space:nowrap !important;
            padding:.38rem .85rem !important;
        }
        @media (max-width:900px) {
            html body .stApp .v1863g-global-action-card {
                padding:.68rem .78rem !important;
                margin:.36rem 0 .48rem 0 !important;
            }
        }
        </style>"""


PUSHOVER_TEST_PANEL_STYLE = """
        <style>
        html body .stApp .visual-truth-pushover-box-v18596 {
            position:relative !important;
            z-index:1 !important;
            display:block !important;
            clear:both !important;
            margin:.72rem 0 .62rem 0 !important;
        }
        html body .stApp .pushover-button-anchor-v18596 {
            display:block !important;
            clear:both !important;
            height:.10rem !important;
            margin:0 !important;
        }
        html body .stApp .v18593-pushover-result {
            display:block !important;
            clear:both !important;
            margin:.48rem 0 .86rem 0 !important;
        }
        html body .stApp .v1863d-pushover-layout-break {
            display:block !important;
            clear:both !important;
            width:100% !important;
            height:1.05rem !important;
            margin:0 0 .35rem 0 !important;
            border-bottom:1px solid rgba(125,211,252,.18) !important;
        }
        html body .stApp .v1863d-auto-form-start {
            display:block !important;
            clear:both !important;
            width:100% !important;
            height:.25rem !important;
        }
        html body .stApp .v1863e-pushover-action-card {
            display:block !important;
            clear:both !important;
            width:100% !important;
            max-width:100% !important;
            margin:.52rem 0 .62rem 0 !important;
            padding:.72rem .88rem !important;
            border:1px solid rgba(125,211,252,.32) !important;
            border-radius:12px !important;
            background:rgba(8,20,42,.54) !important;
            color:#e0f2fe !important;
        }
        html body .stApp .v1863e-pushover-action-card b {
            color:#f8fafc !important;
            -webkit-text-fill-color:#f8fafc !important;
        }
        html body .stApp div[data-testid="stRadio"],
        html body .stApp div[data-testid="stForm"] {
            clear:both !important;
            width:100% !important;
            max-width:100% !important;
            overflow:visible !important;
        }
        @media (max-width:900px) {
            html body .stApp .visual-truth-pushover-box-v18596 {
                margin:.58rem 0 .54rem 0 !important;
                padding:.74rem .82rem !important;
            }
            html body .stApp .v1863d-pushover-layout-break {
                height:.80rem !important;
            }
        }
        </style>"""


def inject_late_shell_styles() -> None:
    st.markdown("""
<style>
/* --- v18.5.96 GLOBAL UPDATE: visible desktop row + real clickable button --- */
html body .stApp .visual-truth-global-box {
    width:100% !important;
    max-width:100% !important;
    min-height:64px !important;
    margin:.56rem 0 .42rem 0 !important;
    padding:.74rem .95rem !important;
    border:1px solid rgba(125,211,252,.88) !important;
    border-left:5px solid #38d5ff !important;
    border-radius:16px !important;
    background:linear-gradient(180deg,rgba(8,47,73,.96),rgba(8,25,48,.96)) !important;
    box-shadow:0 0 0 1px rgba(255,255,255,.10),0 10px 28px rgba(14,165,233,.18) !important;
    display:flex !important;
    align-items:center !important;
    justify-content:space-between !important;
    gap:.85rem !important;
    overflow:visible !important;
    opacity:1 !important;
    filter:none !important;
}
html body .stApp .visual-truth-global-title {
    color:#f8fafc !important;
    -webkit-text-fill-color:#f8fafc !important;
    font-size:1.03rem !important;
    font-weight:1000 !important;
    line-height:1.15 !important;
    letter-spacing:.01em !important;
    white-space:normal !important;
    overflow:visible !important;
}
html body .stApp .visual-truth-global-sub {
    color:#e0f2fe !important;
    -webkit-text-fill-color:#e0f2fe !important;
    font-size:.86rem !important;
    font-weight:850 !important;
    line-height:1.25 !important;
    text-align:right !important;
    white-space:normal !important;
    overflow:visible !important;
    text-overflow:clip !important;
    opacity:1 !important;
}

/* Explicit anchor selector for the real Global button. */
html body .stApp div:has(> .global-update-button-anchor-v18596) + div,
html body .stApp div:has(.global-update-button-anchor-v18596) + div {
    width:100% !important;
    max-width:100% !important;
    min-width:0 !important;
    display:block !important;
    overflow:visible !important;
    opacity:1 !important;
    visibility:visible !important;
}
html body .stApp div:has(> .global-update-button-anchor-v18596) + div [data-testid="stButton"],
html body .stApp div:has(.global-update-button-anchor-v18596) + div [data-testid="stButton"] {
    width:100% !important;
    max-width:100% !important;
    display:block !important;
    overflow:visible !important;
}

/* Broad late primary-button hardening: readable, but no longer forced into giant full-width bars. */
html body .stApp div[data-testid="stButton"] > button[kind="primary"],
html body .stApp div[data-testid="stFormSubmitButton"] > button[kind="primary"],
html body .stApp button[kind="primary"] {
    display:flex !important;
    align-items:center !important;
    justify-content:center !important;
    width:auto !important;
    max-width:100% !important;
    min-width:0 !important;
    min-height:34px !important;
    height:auto !important;
    max-height:none !important;
    padding:.28rem .68rem !important;
    margin:.10rem 0 .16rem 0 !important;
    border-radius:10px !important;
    border:1px solid rgba(56,189,248,.66) !important;
    background:linear-gradient(180deg,rgba(14,116,144,.92) 0%,rgba(8,47,73,.96) 100%) !important;
    color:#ffffff !important;
    -webkit-text-fill-color:#ffffff !important;
    box-shadow:0 0 0 1px rgba(255,255,255,.10),0 5px 14px rgba(14,165,233,.18) !important;
    text-shadow:0 1px 0 rgba(0,0,0,.25) !important;
    font-weight:1000 !important;
    white-space:normal !important;
    overflow-wrap:anywhere !important;
    overflow:visible !important;
    opacity:1 !important;
    filter:none !important;
    visibility:visible !important;
    clip-path:none !important;
}
html body .stApp div[data-testid="stButton"] > button[kind="primary"] *,
html body .stApp div[data-testid="stFormSubmitButton"] > button[kind="primary"] *,
html body .stApp button[kind="primary"] * {
    color:#ffffff !important;
    -webkit-text-fill-color:#ffffff !important;
    font-size:.84rem !important;
    font-weight:1000 !important;
    line-height:1.16 !important;
    white-space:normal !important;
    overflow-wrap:anywhere !important;
    overflow:visible !important;
    text-overflow:clip !important;
    opacity:1 !important;
    visibility:visible !important;
}

/* Disabled buttons must still be readable; they should look inactive, not invisible. */
html body .stApp div[data-testid="stButton"] > button:disabled,
html body .stApp div[data-testid="stFormSubmitButton"] > button:disabled,
html body .stApp button:disabled {
    opacity:.82 !important;
    filter:none !important;
    color:#e0f2fe !important;
    -webkit-text-fill-color:#e0f2fe !important;
    background:linear-gradient(180deg,#334155 0%,#1e293b 100%) !important;
    border:1px solid rgba(148,163,184,.72) !important;
    cursor:not-allowed !important;
}
html body .stApp button:disabled * {
    color:#e0f2fe !important;
    -webkit-text-fill-color:#e0f2fe !important;
    opacity:1 !important;
    visibility:visible !important;
}

/* --- v18.5.96 PUSHOVER: visible status card and vertical full-width buttons --- */
html body .stApp .visual-truth-pushover-box,
html body .stApp .visual-truth-pushover-box-v18596 {
    width:100% !important;
    max-width:100% !important;
    min-height:72px !important;
    margin:.62rem 0 .46rem 0 !important;
    padding:.78rem .95rem !important;
    border:1px solid rgba(125,211,252,.74) !important;
    border-left:5px solid #fbbf24 !important;
    border-radius:16px !important;
    background:linear-gradient(180deg,rgba(8,47,73,.88),rgba(15,23,42,.90)) !important;
    box-shadow:0 0 0 1px rgba(255,255,255,.08),0 8px 22px rgba(14,165,233,.12) !important;
    overflow:visible !important;
    opacity:1 !important;
    filter:none !important;
}
html body .stApp .visual-truth-pushover-title {
    color:#fff7ed !important;
    -webkit-text-fill-color:#fff7ed !important;
    font-size:1rem !important;
    font-weight:1000 !important;
    line-height:1.16 !important;
    margin-bottom:.28rem !important;
}
html body .stApp .visual-truth-pushover-status {
    color:#e0f2fe !important;
    -webkit-text-fill-color:#e0f2fe !important;
    font-size:.84rem !important;
    font-weight:820 !important;
    line-height:1.32 !important;
    margin-bottom:0 !important;
    opacity:1 !important;
}
html body .stApp div:has(> .pushover-button-anchor-v18596) + div,
html body .stApp div:has(.pushover-button-anchor-v18596) + div,
html body .stApp div:has(> .pushover-button-anchor-v18596) + div + div,
html body .stApp div:has(.pushover-button-anchor-v18596) + div + div {
    width:100% !important;
    max-width:100% !important;
    min-width:0 !important;
    display:block !important;
    overflow:visible !important;
    opacity:1 !important;
    visibility:visible !important;
}
html body .stApp .v18593-pushover-result {
    margin:.46rem 0 .42rem 0 !important;
    padding:.64rem .82rem !important;
    border:1px solid rgba(125,211,252,.42) !important;
    border-radius:13px !important;
    background:rgba(8,20,42,.86) !important;
    color:#e0f2fe !important;
    -webkit-text-fill-color:#e0f2fe !important;
    font-size:.86rem !important;
    font-weight:850 !important;
    line-height:1.30 !important;
    opacity:1 !important;
}

/* Build/version chip is trust info, not disabled helper text. */
html body .stApp .ptw-version-chip {
    display:inline-flex !important;
    align-items:center !important;
    gap:.34rem !important;
    max-width:min(72vw, 920px) !important;
    min-width:0 !important;
    padding:.42rem .78rem !important;
    border:1px solid rgba(125,211,252,.92) !important;
    border-radius:999px !important;
    background:linear-gradient(180deg,rgba(8,47,73,.92),rgba(8,32,58,.90)) !important;
    color:#f8fafc !important;
    -webkit-text-fill-color:#f8fafc !important;
    font-size:.88rem !important;
    font-weight:1000 !important;
    line-height:1.12 !important;
    opacity:1 !important;
    white-space:normal !important;
    overflow:visible !important;
    text-overflow:clip !important;
    box-shadow:0 0 0 1px rgba(255,255,255,.10),0 8px 22px rgba(14,165,233,.20) !important;
}
html body .stApp .ptw-sticky-topbar {
    overflow:visible !important;
    padding-right:154px !important;
    box-sizing:border-box !important;
}
html body .stApp .ptw-topbar-right {
    min-width:0 !important;
    max-width:74vw !important;
    overflow:visible !important;
}
@media (min-width:901px) {
    html body .stApp div[data-testid="stExpander"] details,
    html body .stApp div[data-testid="stExpander"] details > div {
        overflow:visible !important;
    }
}
@media (max-width:900px) {
    html body .stApp .visual-truth-global-box {
        display:block !important;
        min-height:0 !important;
    }
    html body .stApp .visual-truth-global-sub {
        text-align:left !important;
        margin-top:.28rem !important;
    }
    html body .stApp .ptw-sticky-topbar { padding-right:148px !important; }
    html body .stApp .ptw-version-chip { max-width:100% !important; font-size:.78rem !important; padding:.34rem .56rem !important; }
    html body .stApp .ptw-topbar-right { max-width:100% !important; width:100% !important; }
}
</style>
""", unsafe_allow_html=True)

    # v18.5.97: Final desktop truth patch after all legacy CSS.
    # Purpose: stop Streamlit toolbar/status Stop overlay from floating over the app,
    # force real Streamlit buttons to fill their containers on desktop, and keep
    # Pushover/Global/top controls readable even when older CSS tried width:auto.
    st.markdown("""
<style>
/* Hide Streamlit runtime chrome that appears as a floating blue Stop button on desktop. */
html body [data-testid="stStatusWidget"],
html body [data-testid="stToolbar"],
html body [data-testid="stDecoration"],
html body #MainMenu,
html body footer {
    display:none !important;
    visibility:hidden !important;
    width:0 !important;
    height:0 !important;
    min-width:0 !important;
    min-height:0 !important;
    max-width:0 !important;
    max-height:0 !important;
    overflow:hidden !important;
    pointer-events:none !important;
}

/* App header/title must not sit under Streamlit chrome or look clipped. */
html body .stApp .ptw-app-title {
    position:relative !important;
    z-index:12 !important;
    display:flex !important;
    align-items:center !important;
    min-height:44px !important;
    margin:.42rem 0 .34rem 0 !important;
    padding:.48rem .56rem .50rem .56rem !important;
    overflow:visible !important;
    color:#f8fafc !important;
    -webkit-text-fill-color:#f8fafc !important;
    font-size:1.38rem !important;
    line-height:1.16 !important;
    font-weight:1000 !important;
}
html body .stApp .ptw-sticky-topbar {
    position:relative !important;
    top:auto !important;
    z-index:11 !important;
    padding:.68rem .82rem !important;
    padding-right:.82rem !important;
    margin:.10rem 0 .70rem 0 !important;
    overflow:visible !important;
    box-sizing:border-box !important;
}
html body .stApp .ptw-topbar-left {
    overflow:visible !important;
}
html body .stApp .ptw-topbar-right,
html body .stApp .ptw-v18570-status-zone {
    min-width:0 !important;
    max-width:none !important;
    overflow:visible !important;
    justify-content:flex-end !important;
}
html body .stApp .ptw-version-chip {
    max-width:min(78vw, 980px) !important;
    min-height:38px !important;
    padding:.48rem .88rem !important;
    font-size:.94rem !important;
    line-height:1.16 !important;
    font-weight:1000 !important;
    color:#f8fafc !important;
    -webkit-text-fill-color:#f8fafc !important;
    background:linear-gradient(180deg,rgba(8,47,73,.98),rgba(8,32,58,.96)) !important;
    border:1px solid rgba(125,211,252,.98) !important;
    box-shadow:0 0 0 1px rgba(255,255,255,.14),0 8px 22px rgba(14,165,233,.22) !important;
    opacity:1 !important;
    overflow:visible !important;
    white-space:normal !important;
}

/* Final app-wide Streamlit button correction. Earlier CSS set width:auto and clipped labels. */
html body .stApp div[data-testid="stButton"],
html body .stApp div[data-testid="stFormSubmitButton"] {
    width:100% !important;
    max-width:100% !important;
    min-width:0 !important;
    display:block !important;
    overflow:visible !important;
    opacity:1 !important;
    visibility:visible !important;
}
html body .stApp div[data-testid="stButton"] > button,
html body .stApp div[data-testid="stFormSubmitButton"] > button {
    display:flex !important;
    align-items:center !important;
    justify-content:center !important;
    gap:.36rem !important;
    width:100% !important;
    max-width:100% !important;
    min-width:0 !important;
    min-height:44px !important;
    height:auto !important;
    max-height:none !important;
    padding:.30rem .58rem !important;
    margin:.04rem 0 .08rem 0 !important;
    border-radius:8px !important;
    box-sizing:border-box !important;
    text-align:center !important;
    white-space:normal !important;
    overflow:visible !important;
    text-overflow:clip !important;
    clip-path:none !important;
    opacity:1 !important;
    filter:none !important;
    visibility:visible !important;
}
html body .stApp div[data-testid="stButton"] > button *,
html body .stApp div[data-testid="stFormSubmitButton"] > button * {
    color:#ffffff !important;
    -webkit-text-fill-color:#ffffff !important;
    font-size:.82rem !important;
    font-weight:850 !important;
    line-height:1.08 !important;
    white-space:normal !important;
    overflow:visible !important;
    text-overflow:clip !important;
    opacity:1 !important;
    visibility:visible !important;
}
html body .stApp div[data-testid="stButton"] > button:disabled,
html body .stApp div[data-testid="stFormSubmitButton"] > button:disabled {
    opacity:.92 !important;
    filter:none !important;
    cursor:not-allowed !important;
}
html body .stApp div[data-testid="stButton"] > button:disabled *,
html body .stApp div[data-testid="stFormSubmitButton"] > button:disabled * {
    color:#e0f2fe !important;
    -webkit-text-fill-color:#e0f2fe !important;
    opacity:1 !important;
}

/* Top trading buttons: one row, same height, no floating or clipping. */
html body .stApp .v18534-control-button-gap {
    height:.38rem !important;
    margin:0 !important;
    padding:0 !important;
    overflow:visible !important;
}
html body .stApp div:has(> .v18534-control-button-gap) + div[data-testid="stHorizontalBlock"],
html body .stApp div:has(.v18534-control-button-gap) + div[data-testid="stHorizontalBlock"] {
    align-items:stretch !important;
    gap:.62rem !important;
    overflow:visible !important;
    margin:.10rem 0 .36rem 0 !important;
}
html body .stApp div:has(> .v18534-control-button-gap) + div[data-testid="stHorizontalBlock"] div[data-testid="column"],
html body .stApp div:has(.v18534-control-button-gap) + div[data-testid="stHorizontalBlock"] div[data-testid="column"] {
    display:flex !important;
    align-items:stretch !important;
    min-width:0 !important;
    overflow:visible !important;
}
html body .stApp div:has(> .v18534-control-button-gap) + div[data-testid="stHorizontalBlock"] div[data-testid="stButton"] > button,
html body .stApp div:has(.v18534-control-button-gap) + div[data-testid="stHorizontalBlock"] div[data-testid="stButton"] > button {
    min-height:48px !important;
    margin:0 !important;
    padding:.58rem .74rem !important;
}

/* Pushover panel: force readable desktop block and full buttons regardless of Streamlit wrappers. */
html body .stApp .visual-truth-pushover-box,
html body .stApp .visual-truth-pushover-box-v18596 {
    display:block !important;
    width:100% !important;
    max-width:100% !important;
    min-height:84px !important;
    margin:.72rem 0 .54rem 0 !important;
    padding:.88rem 1.05rem !important;
    border:1px solid rgba(125,211,252,.92) !important;
    border-left:6px solid #fbbf24 !important;
    border-radius:16px !important;
    background:linear-gradient(180deg,rgba(8,47,73,.96),rgba(15,23,42,.96)) !important;
    box-shadow:0 0 0 1px rgba(255,255,255,.12),0 10px 26px rgba(14,165,233,.18) !important;
    overflow:visible !important;
    opacity:1 !important;
}
html body .stApp .visual-truth-pushover-title {
    color:#fff7ed !important;
    -webkit-text-fill-color:#fff7ed !important;
    font-size:1.05rem !important;
    font-weight:1000 !important;
    line-height:1.15 !important;
}
html body .stApp .visual-truth-pushover-status {
    color:#e0f2fe !important;
    -webkit-text-fill-color:#e0f2fe !important;
    font-size:.88rem !important;
    font-weight:850 !important;
    line-height:1.30 !important;
}
html body .stApp div:has(> .pushover-button-anchor-v18596) + div,
html body .stApp div:has(.pushover-button-anchor-v18596) + div,
html body .stApp div:has(> .pushover-button-anchor-v18596) + div + div,
html body .stApp div:has(.pushover-button-anchor-v18596) + div + div {
    width:100% !important;
    max-width:100% !important;
    min-width:0 !important;
    overflow:visible !important;
    display:block !important;
    opacity:1 !important;
    visibility:visible !important;
}
html body .stApp div:has(> .pushover-button-anchor-v18596) + div button,
html body .stApp div:has(.pushover-button-anchor-v18596) + div button,
html body .stApp div:has(> .pushover-button-anchor-v18596) + div + div button,
html body .stApp div:has(.pushover-button-anchor-v18596) + div + div button {
    min-height:52px !important;
    width:100% !important;
    margin:.10rem 0 .22rem 0 !important;
    background:linear-gradient(180deg,#38d5ff 0%,#0284c7 100%) !important;
    border:1px solid rgba(224,242,254,1) !important;
    box-shadow:0 0 0 1px rgba(255,255,255,.16),0 10px 24px rgba(14,165,233,.28) !important;
}


/* v18.6.3 desktop cleanup: compact global status, no vertical wrapping, smaller control buttons. */
.v1862-global-status-line {
    display:flex !important;
    flex-direction:row !important;
    align-items:center !important;
    justify-content:space-between !important;
    gap:.75rem !important;
    width:100% !important;
    margin:.36rem 0 .48rem 0 !important;
    padding:.36rem .62rem !important;
    border:1px solid rgba(56,189,248,.42) !important;
    border-radius:10px !important;
    background:rgba(8,47,73,.34) !important;
    color:#e0f2fe !important;
    font-size:.78rem !important;
    font-weight:850 !important;
    line-height:1.12 !important;
    white-space:nowrap !important;
    overflow:hidden !important;
}
.v1862-global-status-line span { white-space:nowrap !important; overflow:hidden !important; text-overflow:ellipsis !important; }
html body .stApp .v18534-control-button-gap + div[data-testid="stHorizontalBlock"] .stButton > button {
    min-height:34px !important;
    height:34px !important;
    padding:.22rem .55rem !important;
    border-radius:11px !important;
    white-space:nowrap !important;
    word-break:normal !important;
    overflow-wrap:normal !important;
    font-size:.82rem !important;
}
html body .stApp .v18534-control-button-gap + div[data-testid="stHorizontalBlock"] .stButton > button p {
    white-space:nowrap !important;
    word-break:normal !important;
    overflow-wrap:normal !important;
    font-size:.82rem !important;
    line-height:1.05 !important;
}
html body .stApp [data-testid="stHorizontalBlock"] .stButton > button,
html body .stApp [data-testid="stHorizontalBlock"] .stButton > button p {
    word-break:normal !important;
    overflow-wrap:normal !important;
    hyphens:none !important;
}
@media (min-width: 901px) {
    html body .stApp div[data-testid="stButton"] > button {
        min-height:34px !important;
        padding-top:.22rem !important;
        padding-bottom:.22rem !important;
    }
}

/* Keep expanders/panels from clipping buttons on desktop. */
html body .stApp div[data-testid="stExpander"],
html body .stApp div[data-testid="stExpander"] details,
html body .stApp div[data-testid="stExpander"] details > div,
html body .stApp div[data-testid="stVerticalBlock"],
html body .stApp div[data-testid="stHorizontalBlock"] {
    overflow:visible !important;
}

@media (max-width:900px) {
    html body .stApp .ptw-app-title { font-size:1.18rem !important; min-height:38px !important; margin-top:.24rem !important; }
    html body .stApp .ptw-sticky-topbar { padding:.56rem .60rem !important; margin-bottom:.52rem !important; }
    html body .stApp .ptw-topbar-right { width:100% !important; max-width:100% !important; justify-content:flex-start !important; }
    html body .stApp .ptw-version-chip { max-width:100% !important; font-size:.80rem !important; }
    html body .stApp .v18532-status-row {
        display:flex !important;
        flex-wrap:wrap !important;
        align-items:center !important;
        gap:.36rem .42rem !important;
    }
    html body .stApp .v18534-trading-control-stack,
    html body .stApp .v18534-trading-help {
        display:block !important;
        width:100% !important;
        max-width:100% !important;
        min-width:0 !important;
        line-height:1.25 !important;
        white-space:normal !important;
        overflow:visible !important;
    }
    html body .stApp div:has(> .v18534-control-button-gap) + div[data-testid="stHorizontalBlock"],
    html body .stApp div:has(.v18534-control-button-gap) + div[data-testid="stHorizontalBlock"] {
        display:grid !important;
        grid-template-columns:repeat(2, minmax(0, 1fr)) !important;
        gap:.46rem !important;
    }
    html body .stApp div:has(> .v18534-control-button-gap) + div[data-testid="stHorizontalBlock"] div[data-testid="column"],
    html body .stApp div:has(.v18534-control-button-gap) + div[data-testid="stHorizontalBlock"] div[data-testid="column"] {
        width:100% !important;
        min-width:0 !important;
    }
    html body .stApp .v18534-control-button-gap + div[data-testid="stHorizontalBlock"] .stButton > button,
    html body .stApp .v18534-control-button-gap + div[data-testid="stHorizontalBlock"] .stButton > button p {
        min-height:40px !important;
        height:auto !important;
        font-size:.82rem !important;
        line-height:1.08 !important;
    }
    html body .stApp div[data-testid="stButton"] > button,
    html body .stApp div[data-testid="stFormSubmitButton"] > button { min-height:42px !important; }
}
</style>
""", unsafe_allow_html=True)



    st.markdown("""
<style>
/* v18.6.34 Dashboard 2026 Phase 3: compact rail, clean topbar, tile-like control center */
html body section[data-testid="stSidebar"] {
    width: 94px !important;
    min-width: 94px !important;
    max-width: 94px !important;
    background: linear-gradient(180deg, #020617 0%, #07111f 100%) !important;
    border-right: 1px solid rgba(56,189,248,.18) !important;
    box-shadow: 12px 0 30px rgba(0,0,0,.20) !important;
}
html body section[data-testid="stSidebar"] > div:first-child {
    padding: .72rem .46rem !important;
}
html body section[data-testid="stSidebar"] .sidebar-section-title {
    font-size: 0 !important;
    margin: .15rem 0 .45rem 0 !important;
}
html body section[data-testid="stSidebar"] .sidebar-section-title::before {
    content: "⚙️";
    display:flex;
    align-items:center;
    justify-content:center;
    width:42px; height:42px;
    margin:0 auto .25rem auto;
    border-radius:16px;
    border:1px solid rgba(125,211,252,.42);
    background:linear-gradient(135deg, rgba(14,165,233,.28), rgba(15,23,42,.90));
    box-shadow:0 10px 22px rgba(14,165,233,.12);
    font-size:1.1rem;
}
html body section[data-testid="stSidebar"] .auth-sidebar-card {
    padding:.46rem .34rem !important;
    border-radius:18px !important;
    background:linear-gradient(180deg, rgba(15,23,42,.86), rgba(2,6,23,.76)) !important;
    border-color:rgba(125,211,252,.20) !important;
}
html body section[data-testid="stSidebar"] .auth-sidebar-title,
html body section[data-testid="stSidebar"] .auth-mini-heading,
html body section[data-testid="stSidebar"] .sidebar-small-note,
html body section[data-testid="stSidebar"] .stCaptionContainer,
html body section[data-testid="stSidebar"] p {
    font-size:.64rem !important;
    line-height:1.12 !important;
    text-align:center !important;
}
html body section[data-testid="stSidebar"] .auth-sidebar-user,
html body section[data-testid="stSidebar"] .auth-user-row {
    flex-direction:column !important;
    gap:.10rem !important;
    text-align:center !important;
    font-size:.62rem !important;
}
html body section[data-testid="stSidebar"] div[data-testid="stButton"] > button,
html body section[data-testid="stSidebar"] button {
    width:100% !important;
    min-height:40px !important;
    border-radius:16px !important;
    padding:.34rem .28rem !important;
    font-size:.66rem !important;
    font-weight:950 !important;
    background:linear-gradient(180deg, rgba(14,165,233,.24), rgba(15,23,42,.92)) !important;
    border:1px solid rgba(125,211,252,.30) !important;
}
html body section[data-testid="stSidebar"] label {
    font-size:.62rem !important;
    line-height:1.10 !important;
}
html body section[data-testid="stSidebar"] div[data-testid="stCheckbox"] label {
    align-items:flex-start !important;
}
html body .stApp .dash2026-section-label {
    margin-top:.28rem !important;
    letter-spacing:.08em !important;
}
html body .stApp .dash2026-kpi-grid {
    gap:.74rem !important;
    margin:.42rem 0 .42rem 0 !important;
}
html body .stApp .dash2026-kpi-card {
    min-height:82px !important;
    border-radius:20px !important;
    padding:.78rem .92rem !important;
    box-shadow:0 18px 46px rgba(0,0,0,.22), 0 0 0 1px rgba(255,255,255,.04) inset !important;
}
html body .stApp .dash2026-kpi-value {
    font-size:1.82rem !important;
    line-height:1 !important;
}
html body .stApp .ticker-card,
html body .stApp .live-banner-card,
html body .stApp .special-watch-card {
    min-height:34px !important;
    height:34px !important;
}
html body .stApp div[data-testid="stExpander"] details {
    border-radius:16px !important;
    background:rgba(8,16,34,.38) !important;
    border-color:rgba(125,211,252,.18) !important;
}
html body .stApp div[data-testid="stExpander"] details summary {
    min-height:42px !important;
    background:linear-gradient(180deg, rgba(8,47,73,.44), rgba(8,16,34,.84)) !important;
    border-color:rgba(125,211,252,.24) !important;
}
html body .stApp .ptw-control-hero {
    border-radius:22px !important;
    padding:1.05rem 1.12rem !important;
    margin:.56rem 0 .70rem 0 !important;
    background:radial-gradient(circle at top left, rgba(56,189,248,.22), transparent 38%), linear-gradient(135deg, rgba(8,47,73,.90), rgba(15,23,42,.94) 54%, rgba(6,78,59,.54)) !important;
}
html body .stApp .ptw-control-selector-shell {
    border-radius:22px !important;
    padding:1.0rem !important;
    background:linear-gradient(135deg, rgba(2,6,23,.62), rgba(8,47,73,.50)) !important;
    border-color:rgba(125,211,252,.30) !important;
}
html body .stApp .ptw-control-selector-shell div[data-testid="stButton"] button {
    min-height:58px !important;
    border-radius:18px !important;
    justify-content:flex-start !important;
    padding:.62rem .82rem !important;
    background:linear-gradient(135deg, rgba(15,23,42,.92), rgba(8,47,73,.55)) !important;
    border-color:rgba(125,211,252,.24) !important;
    box-shadow:0 14px 32px rgba(0,0,0,.16) !important;
}
html body .stApp .ptw-control-selector-shell div[data-testid="stButton"] button[kind="primary"],
html body .stApp .ptw-control-selector-shell div[data-testid="stButton"] button[data-testid="baseButton-primary"] {
    background:linear-gradient(135deg, rgba(6,78,59,.90), rgba(14,165,233,.34)) !important;
    border-color:rgba(34,197,94,.55) !important;
    box-shadow:0 18px 44px rgba(34,197,94,.14) !important;
}
html body .stApp .v18-dark-row {
    border-radius:14px !important;
    border-color:rgba(125,211,252,.14) !important;
    background:rgba(2,6,23,.38) !important;
}

/* Phase 3 polish: mindre topplinje, færre rammer, mer arbeidsflate */
html body .stApp .ptw-sticky-topbar {
    padding:.42rem .58rem !important;
    margin:.10rem 0 .34rem 0 !important;
    border-radius:18px !important;
    background:linear-gradient(135deg, rgba(2,6,23,.84), rgba(8,47,73,.42)) !important;
    border-color:rgba(125,211,252,.14) !important;
}
html body .stApp .ptw-version-chip {
    font-size:.76rem !important;
    padding:.26rem .52rem !important;
    border-radius:999px !important;
    color:#bae6fd !important;
    background:rgba(15,23,42,.72) !important;
    border:1px solid rgba(125,211,252,.28) !important;
    box-shadow:none !important;
}
html body .stApp .ptw-pill {
    font-size:.72rem !important;
    padding:.22rem .46rem !important;
}
html body .stApp .dash2026-section-label {
    margin:.18rem 0 .22rem 0 !important;
    font-size:.68rem !important;
    opacity:.76 !important;
}
html body .stApp .dash2026-banner-label { display:none !important; }
html body .stApp .dash2026-kpi-grid {
    margin:.18rem 0 .24rem 0 !important;
    gap:.54rem !important;
}
html body .stApp .dash2026-kpi-card {
    border-color:rgba(125,211,252,.16) !important;
    box-shadow:0 12px 32px rgba(0,0,0,.18) !important;
}
html body .stApp .dash2026-kpi-label { font-size:.68rem !important; opacity:.82 !important; }
html body .stApp .dash2026-kpi-sub { font-size:.68rem !important; opacity:.72 !important; }
html body .stApp .ptw-control-hero {
    margin:.34rem 0 .42rem 0 !important;
    padding:.78rem .92rem !important;
    border-radius:20px !important;
    border-color:rgba(125,211,252,.22) !important;
}
html body .stApp .ptw-control-eyebrow { display:none !important; }
html body .stApp .ptw-control-title { font-size:1.34rem !important; }
html body .stApp .ptw-control-caption { font-size:.78rem !important; max-width:56rem !important; opacity:.78 !important; }
html body .stApp .ptw-control-active-chip { font-size:.70rem !important; padding:.24rem .46rem !important; }
html body .stApp .ptw-status-line { display:none !important; }
html body .stApp .ptw-control-selector-title { display:none !important; }
html body .stApp .ptw-control-selector-shell {
    margin:.30rem 0 .40rem 0 !important;
    padding:.64rem !important;
    border-radius:20px !important;
    border-color:rgba(125,211,252,.16) !important;
    background:rgba(2,6,23,.38) !important;
    box-shadow:none !important;
}
html body .stApp .ptw-control-mini-title {
    margin:.36rem 0 .22rem 0 !important;
    font-size:.70rem !important;
    letter-spacing:.08em !important;
    color:#93c5fd !important;
    text-transform:uppercase !important;
}
html body .stApp .ptw-control-selector-shell div[data-testid="stButton"] button {
    min-height:66px !important;
    border-radius:18px !important;
    padding:.58rem .70rem !important;
    font-size:.80rem !important;
    justify-content:flex-start !important;
    border-color:rgba(125,211,252,.16) !important;
    background:linear-gradient(135deg, rgba(15,23,42,.92), rgba(8,47,73,.36)) !important;
    box-shadow:0 10px 24px rgba(0,0,0,.16) !important;
}
html body .stApp .ptw-control-selector-shell div[data-testid="stButton"] button[kind="primary"],
html body .stApp .ptw-control-selector-shell div[data-testid="stButton"] button[data-testid="baseButton-primary"] {
    background:linear-gradient(135deg, rgba(6,78,59,.82), rgba(14,165,233,.26)) !important;
    border-color:rgba(34,197,94,.42) !important;
}
html body .stApp .ptw-control-submenu {
    border-color:rgba(125,211,252,.13) !important;
    background:rgba(2,6,23,.24) !important;
    box-shadow:none !important;
}
html body .stApp div[data-testid="stExpander"] details {
    border-color:rgba(125,211,252,.10) !important;
    box-shadow:none !important;
}
@media (max-width:900px) {
  html body section[data-testid="stSidebar"] { max-width:min(88vw, 340px) !important; width:min(88vw, 340px) !important; }
}


/* v18.6.36: Sidebar Rescue + clean version header */
html body section[data-testid="stSidebar"] {
  min-width: 58px !important;
  border-right: 1px solid rgba(125,211,252,.16) !important;
}
html body [data-testid="collapsedControl"],
html body [data-testid="stSidebarCollapsedControl"],
html body button[kind="header"]:has(svg) {
  position: fixed !important;
  top: .55rem !important;
  left: .55rem !important;
  z-index: 1000000 !important;
  opacity: 1 !important;
  visibility: visible !important;
}
html body section[data-testid="stSidebar"] .sidebar-section-title {
  font-size: .76rem !important;
  letter-spacing: .08em !important;
  margin: .4rem 0 .45rem 0 !important;
  color: #bae6fd !important;
}
html body section[data-testid="stSidebar"] .sidebar2026-nav {
  display:flex;
  flex-direction:column;
  gap:.36rem;
  margin:.25rem 0 .55rem 0;
}
html body section[data-testid="stSidebar"] .sidebar2026-nav-item {
  display:flex;
  align-items:center;
  gap:.45rem;
  min-height:34px;
  padding:.32rem .42rem;
  border-radius:14px;
  border:1px solid rgba(125,211,252,.16);
  background:rgba(15,23,42,.58);
  color:#e5f3ff;
  font-weight:850;
  font-size:.78rem;
  white-space:nowrap;
}
html body section[data-testid="stSidebar"] .sidebar-small-note,
html body section[data-testid="stSidebar"] div[data-testid="stCaptionContainer"] {
  font-size:.68rem !important;
  line-height:1.25 !important;
  color:#a8c7dd !important;
}
html body .stApp .ptw-title-chip {
  font-size: .72rem !important;
  padding: .24rem .50rem !important;
}
html body .stApp .ptw-global-busy-fixed {
  display:none !important;
}
@media (max-width:760px) {
  html body [data-testid="collapsedControl"],
  html body [data-testid="stSidebarCollapsedControl"] {
    display:flex !important;
    width:38px !important;
    height:38px !important;
    border-radius:999px !important;
    background:rgba(8,47,73,.94) !important;
    border:1px solid rgba(125,211,252,.55) !important;
    box-shadow:0 8px 24px rgba(0,0,0,.35) !important;
  }
  html body section[data-testid="stSidebar"] .sidebar2026-nav-item span {
    font-size:.76rem !important;
  }
}



/* v18.6.38: Sidebar Guard - menyen skal aldri kunne forsvinne eller bli mikroskopisk */
html body section[data-testid="stSidebar"] {
  width: 142px !important;
  min-width: 142px !important;
  max-width: 142px !important;
  transform: translateX(0) !important;
  visibility: visible !important;
  opacity: 1 !important;
  background: linear-gradient(180deg, #020617 0%, #07111f 100%) !important;
  z-index: 999999 !important;
}
html body section[data-testid="stSidebar"] > div:first-child {
  padding: .72rem .54rem !important;
}
/* Skjul native Streamlit-pilene. De kunne låse brukeren uten meny. */
html body [data-testid="collapsedControl"],
html body [data-testid="stSidebarCollapsedControl"],
html body button[title*="sidebar" i],
html body button[aria-label*="sidebar" i] {
  display: none !important;
  pointer-events: none !important;
}
html body section[data-testid="stSidebar"] .sidebar-section-title {
  font-size: .72rem !important;
  line-height: 1.05 !important;
  letter-spacing: .10em !important;
  text-align: center !important;
  margin: .28rem 0 .55rem 0 !important;
  color: #bae6fd !important;
  text-transform: uppercase !important;
}
html body section[data-testid="stSidebar"] .sidebar-section-title::before {
  display: none !important;
  content: none !important;
}
html body section[data-testid="stSidebar"] .sidebar2026-nav {
  display: flex !important;
  flex-direction: column !important;
  gap: .44rem !important;
  margin: .10rem 0 .72rem 0 !important;
}
html body section[data-testid="stSidebar"] .sidebar2026-nav-item {
  display: grid !important;
  grid-template-columns: 25px 1fr !important;
  align-items: center !important;
  gap: .42rem !important;
  min-height: 42px !important;
  padding: .42rem .50rem !important;
  border-radius: 16px !important;
  border: 1px solid rgba(125,211,252,.22) !important;
  background: linear-gradient(135deg, rgba(8,47,73,.72), rgba(15,23,42,.84)) !important;
  color: #e5f3ff !important;
  font-weight: 900 !important;
  font-size: .78rem !important;
  box-shadow: 0 8px 20px rgba(0,0,0,.18) !important;
}
html body section[data-testid="stSidebar"] .sidebar2026-nav-item b {
  display:flex !important; align-items:center !important; justify-content:center !important;
  width:25px !important; height:25px !important; border-radius:10px !important;
  background: rgba(14,165,233,.16) !important;
  font-size: .95rem !important;
}
html body section[data-testid="stSidebar"] .sidebar2026-nav-item span {
  display:block !important;
  font-size:.78rem !important;
  line-height:1.05 !important;
  white-space:nowrap !important;
}
html body section[data-testid="stSidebar"] div[data-testid="stButton"] > button,
html body section[data-testid="stSidebar"] button {
  min-height: 40px !important;
  font-size: .76rem !important;
  border-radius: 14px !important;
  padding: .36rem .42rem !important;
}
html body section[data-testid="stSidebar"] label,
html body section[data-testid="stSidebar"] p,
html body section[data-testid="stSidebar"] .stMarkdown,
html body section[data-testid="stSidebar"] .stCaptionContainer {
  font-size: .72rem !important;
  line-height: 1.22 !important;
}
html body section[data-testid="stSidebar"] div[data-testid="stExpander"] details {
  border-radius: 16px !important;
  border: 1px solid rgba(125,211,252,.18) !important;
  background: rgba(15,23,42,.58) !important;
}
html body section[data-testid="stSidebar"] div[data-testid="stExpander"] summary {
  min-height: 38px !important;
  font-size: .74rem !important;
  font-weight: 900 !important;
}
@media (max-width: 760px) {
  html body section[data-testid="stSidebar"] {
    width: 116px !important;
    min-width: 116px !important;
    max-width: 116px !important;
  }
  html body section[data-testid="stSidebar"] .sidebar2026-nav-item {
    grid-template-columns: 1fr !important;
    justify-items: center !important;
    min-height: 48px !important;
    padding: .40rem .28rem !important;
    gap: .18rem !important;
  }
  html body section[data-testid="stSidebar"] .sidebar2026-nav-item span {
    font-size: .62rem !important;
    white-space: normal !important;
    text-align: center !important;
  }
  html body .stApp .block-container {
    padding-left: .45rem !important;
    padding-right: .45rem !important;
  }
}

/* v18.6.35: Mobile Rescue - egen mobil-layout i stedet for krympet desktop */
@media (max-width: 760px) {
  html, body, .stApp {
    overflow-x: hidden !important;
    width: 100% !important;
  }
  html body .stApp .block-container {
    padding: .32rem .42rem 1.2rem .42rem !important;
    max-width: 100% !important;
  }
  html body .stApp .ptw-sticky-topbar {
    position: sticky !important;
    top: 0 !important;
    z-index: 20 !important;
    padding: .38rem .46rem !important;
    margin: 0 0 .34rem 0 !important;
    border-radius: 0 0 16px 16px !important;
  }
  html body .stApp .ptw-title,
  html body .stApp .ptw-app-title,
  html body .stApp h1 {
    font-size: 1.02rem !important;
    line-height: 1.08 !important;
  }
  html body .stApp .ptw-subtitle,
  html body .stApp .ptw-pill:not(.ptw-version-chip) {
    display: none !important;
  }
  html body .stApp .ptw-version-chip {
    font-size: .62rem !important;
    padding: .18rem .38rem !important;
  }
  html body .stApp .dash2026-kpi-grid {
    display: grid !important;
    grid-template-columns: 1fr !important;
    gap: .42rem !important;
    margin: .28rem 0 .48rem 0 !important;
  }
  html body .stApp .dash2026-kpi-card {
    min-height: 62px !important;
    padding: .58rem .68rem !important;
    border-radius: 15px !important;
  }
  html body .stApp .dash2026-kpi-value {
    font-size: 1.15rem !important;
    line-height: 1.05 !important;
    word-break: break-word !important;
  }
  html body .stApp .dash2026-kpi-label,
  html body .stApp .dash2026-kpi-sub {
    font-size: .64rem !important;
  }
  html body .stApp .ticker-tape-wrap {
    min-height: 38px !important;
    max-height: 42px !important;
    border-radius: 10px !important;
    margin: .12rem 0 .28rem 0 !important;
  }
  html body .stApp .ticker-tape-track {
    gap: 5px !important;
    padding: 4px 5px !important;
  }
  html body .stApp .ticker-tape-item {
    min-width: 168px !important;
    width: 168px !important;
    height: 32px !important;
    grid-template-columns: 16px 78px 54px !important;
    gap: 4px !important;
    padding: 3px 5px !important;
  }
  html body .stApp .ticker-alert-marker { width: 16px !important; height: 16px !important; font-size: .62rem !important; }
  html body .stApp .ticker-market { display:none !important; }
  html body .stApp .ticker-title { font-size: .62rem !important; margin-bottom: 1px !important; }
  html body .stApp .ticker-price { font-size: .66rem !important; line-height: 1 !important; }
  html body .stApp .ticker-change { font-size: .58rem !important; margin-top: 0 !important; }
  html body .stApp .ticker-spark svg { width: 54px !important; height: 16px !important; }
  html body .stApp div[data-testid="stExpander"] details summary {
    min-height: 34px !important;
    padding: .22rem .42rem !important;
  }
  html body .stApp div[data-testid="stExpander"] details summary p {
    font-size: .76rem !important;
  }
  html body .stApp .ptw-control-hero {
    padding: .58rem .62rem !important;
    margin: .32rem 0 .34rem 0 !important;
    border-radius: 16px !important;
  }
  html body .stApp .ptw-control-title { font-size: 1.02rem !important; }
  html body .stApp .ptw-control-caption { font-size: .66rem !important; line-height: 1.2 !important; }
  html body .stApp .ptw-control-selector-shell {
    padding: .42rem !important;
    border-radius: 16px !important;
  }
  html body .stApp .ptw-control-selector-shell div[data-testid="stButton"] button {
    min-height: 48px !important;
    padding: .44rem .52rem !important;
    font-size: .72rem !important;
    border-radius: 14px !important;
  }
  html body .stApp [data-testid="stHorizontalBlock"] {
    gap: .32rem !important;
  }
  html body .stApp [data-testid="stHorizontalBlock"] > div {
    min-width: 0 !important;
  }
  html body .stApp div[data-testid="stDataFrame"],
  html body .stApp div[data-testid="stTable"],
  html body .stApp .element-container:has(table) {
    overflow-x: auto !important;
    max-width: 100% !important;
  }
  html body .stApp .v18-dark-row,
  html body .stApp .visual-truth-empty-state {
    font-size: .68rem !important;
    padding: .42rem .52rem !important;
    border-radius: 12px !important;
  }
  html body section[data-testid="stSidebar"] {
    max-width: 78vw !important;
    width: 78vw !important;
  }
}

@media (max-width: 420px) {
  html body .stApp .ticker-tape-item {
    min-width: 150px !important;
    width: 150px !important;
    grid-template-columns: 15px 72px 48px !important;
  }
  html body .stApp .ticker-spark svg { width: 48px !important; }
  html body .stApp .dash2026-kpi-card { min-height: 58px !important; }
}
</style>
""", unsafe_allow_html=True)


def inject_mobile_drawer_styles() -> None:
    st.markdown("""
<style>
/* v19.0.15 mobile drawer: ekte mobiltilgang til høyremenyen. */
.mobile-drawer-v19015 { display: none; }
@media (max-width: 760px) {
  html body .mobile-drawer-v19015 {
    display: block !important;
    position: fixed !important;
    top: calc(10px + env(safe-area-inset-top)) !important;
    right: 10px !important;
    z-index: 2147483300 !important;
  }
  html body .mobile-drawer-v19015 > summary {
    list-style: none !important;
    cursor: pointer !important;
    min-width: 94px !important;
    min-height: 54px !important;
    display: inline-flex !important;
    align-items: center !important;
    justify-content: center !important;
    gap: 7px !important;
    border-radius: 999px !important;
    color: #ffffff !important;
    -webkit-text-fill-color: #ffffff !important;
    background: linear-gradient(180deg, #0ea5e9, #0369a1) !important;
    border: 1px solid rgba(186,230,253,.92) !important;
    box-shadow: 0 8px 24px rgba(0,0,0,.46) !important;
    font-weight: 950 !important;
    user-select: none !important;
  }
  html body .mobile-drawer-v19015 > summary::-webkit-details-marker { display: none !important; }
  html body .mobile-drawer-v19015 > summary span {
    font-size: 1.18rem !important;
    line-height: 1 !important;
  }
  html body .mobile-drawer-v19015 > summary b {
    font-size: .93rem !important;
    line-height: 1 !important;
    color: #ffffff !important;
  }
  html body .mobile-drawer-v19015[open]::before {
    content: "" !important;
    position: fixed !important;
    inset: 0 !important;
    z-index: 2147483200 !important;
    background: rgba(2, 6, 23, .78) !important;
    backdrop-filter: blur(5px) !important;
  }
  html body .mobile-drawer-v19015[open] > summary {
    position: fixed !important;
    top: calc(10px + env(safe-area-inset-top)) !important;
    right: 10px !important;
    z-index: 2147483400 !important;
  }
  html body .mobile-drawer-panel-v19015 {
    display: none !important;
  }
  html body .mobile-drawer-v19015[open] .mobile-drawer-panel-v19015 {
    display: block !important;
    position: fixed !important;
    top: calc(64px + env(safe-area-inset-top)) !important;
    left: 10px !important;
    right: 10px !important;
    bottom: calc(78px + env(safe-area-inset-bottom)) !important;
    overflow-y: auto !important;
    -webkit-overflow-scrolling: touch !important;
    padding: 12px !important;
    border-radius: 24px !important;
    background: linear-gradient(180deg, rgba(15,23,42,.99), rgba(2,6,23,.99)) !important;
    border: 1px solid rgba(56,189,248,.42) !important;
    box-shadow: 0 18px 48px rgba(0,0,0,.62) !important;
    z-index: 2147483350 !important;
  }
  html body .mobile-drawer-head-v19015 {
    display: flex !important;
    justify-content: space-between !important;
    gap: 12px !important;
    align-items: flex-start !important;
    padding: 8px 8px 12px 8px !important;
    border-bottom: 1px solid rgba(148,163,184,.24) !important;
    margin-bottom: 10px !important;
  }
  html body .mobile-drawer-head-v19015 b {
    display: block !important;
    color: #f8fafc !important;
    font-size: 1.04rem !important;
    line-height: 1.12 !important;
  }
  html body .mobile-drawer-head-v19015 small,
  html body .mobile-drawer-head-v19015 em {
    display: block !important;
    color: #cbd5e1 !important;
    font-size: .74rem !important;
    line-height: 1.25 !important;
    font-style: normal !important;
  }
  html body .mobile-drawer-grid-v19015 {
    display: grid !important;
    grid-template-columns: 1fr !important;
    gap: 8px !important;
  }
  html body .mobile-drawer-link-v19015 {
    min-height: 58px !important;
    display: grid !important;
    grid-template-columns: 44px 1fr !important;
    gap: 10px !important;
    align-items: center !important;
    padding: 10px 12px !important;
    border-radius: 17px !important;
    text-decoration: none !important;
    color: #f8fafc !important;
    -webkit-text-fill-color: #f8fafc !important;
    background: rgba(15, 23, 42, .94) !important;
    border: 1px solid rgba(148,163,184,.24) !important;
  }
  html body .mobile-drawer-link-v19015:focus,
  html body .mobile-drawer-link-v19015:hover {
    border-color: rgba(125,211,252,.92) !important;
    background: rgba(14, 116, 144, .55) !important;
    outline: 2px solid rgba(125,211,252,.58) !important;
    outline-offset: 2px !important;
  }
  html body .mobile-drawer-icon-v19015 {
    width: 42px !important;
    height: 42px !important;
    display: inline-flex !important;
    align-items: center !important;
    justify-content: center !important;
    border-radius: 14px !important;
    background: rgba(14,165,233,.18) !important;
    border: 1px solid rgba(56,189,248,.38) !important;
    font-size: 1.18rem !important;
  }
  html body .mobile-drawer-link-v19015 b {
    display: block !important;
    color: #f8fafc !important;
    -webkit-text-fill-color: #f8fafc !important;
    font-size: .97rem !important;
    line-height: 1.18 !important;
    white-space: normal !important;
    word-break: normal !important;
    overflow-wrap: anywhere !important;
  }
  html body .mobile-drawer-link-v19015 small {
    display: block !important;
    color: #cbd5e1 !important;
    -webkit-text-fill-color: #cbd5e1 !important;
    font-size: .72rem !important;
    line-height: 1.18 !important;
    margin-top: 2px !important;
    white-space: normal !important;
  }
}

/* v18.6.45 final mobile/dashboard guard: overrides old sidebar CSS blocks. */
.mobile-bottom-nav-v18644 { display:none; }
@media (max-width: 760px) {
  html body section[data-testid="stSidebar"] {
    display: none !important;
    visibility: hidden !important;
    pointer-events: none !important;
    width: 0 !important;
    min-width: 0 !important;
    max-width: 0 !important;
  }
  html body .mobile-bottom-nav-v18644 {
    position: fixed !important;
    left: 0 !important;
    right: 0 !important;
    bottom: 0 !important;
    height: 66px !important;
    display: flex !important;
    overflow-x: auto !important;
    overflow-y: hidden !important;
    scrollbar-width: thin !important;
    -webkit-overflow-scrolling: touch !important;
    gap: 4px !important;
    padding: 6px 8px calc(6px + env(safe-area-inset-bottom)) 8px !important;
    z-index: 2147483000 !important;
    background: rgba(2, 6, 23, .97) !important;
    border-top: 1px solid rgba(56,189,248,.38) !important;
    box-shadow: 0 -12px 32px rgba(0,0,0,.46) !important;
  }
  html body .mobile-bottom-nav-v18644 a {
    min-width: 72px !important;
    flex: 1 0 72px !important;
    height: 52px !important;
    display: flex !important;
    flex-direction: column !important;
    align-items: center !important;
    justify-content: center !important;
    gap: 2px !important;
    border-radius: 14px !important;
    text-decoration: none !important;
    color: #e0f2fe !important;
    background: linear-gradient(180deg, rgba(14,56,90,.88), rgba(8,30,55,.92)) !important;
    border: 1px solid rgba(96,165,250,.30) !important;
  }
  html body .mobile-bottom-nav-v18644 b { font-size: 1.05rem !important; line-height: 1 !important; }
  html body .mobile-bottom-nav-v18644 span {
    font-size: .58rem !important;
    line-height: 1 !important;
    font-weight: 900 !important;
    white-space: nowrap !important;
    overflow: hidden !important;
    text-overflow: ellipsis !important;
    max-width: 100% !important;
  }
  html body .stApp .block-container {
    padding-left: .55rem !important;
    padding-right: .55rem !important;
    padding-bottom: 5.6rem !important;
    max-width: 100% !important;
  }
  html body .stApp .ptw-sticky-topbar {
    margin-top: .35rem !important;
    padding: .65rem .55rem !important;
    text-align: center !important;
  }
  html body .stApp .ptw-app-title { font-size: 1.32rem !important; justify-content: center !important; }
  html body .stApp .dash2026-kpi-grid { grid-template-columns: 1fr !important; gap: .55rem !important; }
  html body .stApp .dash2026-kpi-card { min-height: 76px !important; padding: .72rem .78rem !important; }
  html body .stApp .dash2026-kpi-value { font-size: 1.48rem !important; }
  html body .stApp .dash2026-kpi-sub { font-size: .76rem !important; line-height: 1.15 !important; }
  html body .stApp .stCaptionContainer,
  html body .stApp div[data-testid="stCaptionContainer"] {
    font-size: .68rem !important;
    line-height: 1.12 !important;
    max-height: 2.35em !important;
    overflow: hidden !important;
    opacity: .72 !important;
  }
  html body .stApp .ticker-tape,
  html body .stApp .ticker-tape-track,
  html body .stApp .live-banner-strip,
  html body .stApp .special-watch-strip {
    overflow: hidden !important;
    min-height: 42px !important;
    max-height: 46px !important;
  }
  html body .stApp .ticker-card,
  html body .stApp .live-banner-card,
  html body .stApp .special-watch-card,
  html body .stApp .ticker-tape-item {
    height: 40px !important;
    min-height: 40px !important;
    max-height: 40px !important;
    min-width: 170px !important;
  }
}
</style>
""", unsafe_allow_html=True)
