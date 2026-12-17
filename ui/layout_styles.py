"""App layout, view density, and shared metric styling."""

import streamlit as st


def inject_application_layout_styles() -> None:
    st.markdown("""
<style>
:root {
    --bg-main: #0f172a;
    --bg-sidebar: #020617;
    --bg-card: #111827;
    --bg-card-2: #1e293b;
    --border: #334155;
    --text-main: #f8fafc;
    --text-soft: #cbd5e1;
    --text-muted: #94a3b8;
    --green: #22c55e;
    --yellow: #f59e0b;
    --red: #ef4444;
    --blue: #38bdf8;
}

.stApp {
    background: var(--bg-main);
    color: var(--text-main);
}

.block-container {
    padding-top: 1.2rem;
    padding-bottom: 2.5rem;
    max-width: 1500px;
}

[data-testid="stSidebar"] {
    background: var(--bg-sidebar);
    border-right: 1px solid var(--border);
}

/* V14.12 / Oppgave 81-83: mobil skal ikke ha en halv sidebar synlig.
   Streamlit får bruke sin egen drawer-knapp på mobil, mens hovedsiden har et kompakt
   Kontrollsenter som funksjonell fallback. */
[data-testid="stSidebar"] * { box-sizing: border-box; }
@media (max-width: 900px) {

section[data-testid="stSidebar"] {
        background: #020617 !important;
        border-right: 1px solid rgba(148,163,184,0.28) !important;
        max-width: min(88vw, 340px) !important;
    }
    section[data-testid="stSidebar"] > div:first-child {
        padding-top: 0.65rem !important;
    }
}

html, body, [class*="css"], p, span, div {
    color: var(--text-main);
}

h1, h2, h3, h4 {
    color: var(--text-main) !important;
    font-weight: 800 !important;
}

label, [data-testid="stWidgetLabel"] {
    color: var(--text-soft) !important;
    font-weight: 700 !important;
}

.card {
    background: linear-gradient(180deg, #111827 0%, #0f172a 100%);
    border: 1px solid var(--border);
    border-radius: 18px;
    padding: 18px;
    margin-bottom: 12px;
    box-shadow: 0 8px 22px rgba(0,0,0,0.22);
}

.small {
    color: var(--text-soft);
    font-size: 0.95rem;
}

.good {
    color: var(--green);
    font-weight: 900;
}

.mid {
    color: var(--yellow);
    font-weight: 900;
}

.bad {
    color: var(--red);
    font-weight: 900;
}

[data-testid="stMetric"] {
    background: #111827;
    border: 1px solid var(--border);
    padding: 16px;
    border-radius: 16px;
    box-shadow: 0 6px 18px rgba(0,0,0,0.18);
}

[data-testid="stMetricLabel"] {
    color: var(--text-soft) !important;
    font-size: 0.95rem !important;
    font-weight: 800 !important;
}

[data-testid="stMetricValue"] {
    color: #ffffff !important;
    font-size: 1.75rem !important;
    font-weight: 900 !important;
}

.stAlert {
    border-radius: 14px;
    font-size: 1rem;
}

.stButton > button {
    border-radius: 14px;
    border: 1px solid var(--border);
    background: #0ea5e9;
    color: white;
    font-weight: 800;
    padding: 0.55rem 1rem;
}

.stButton > button:hover {
    background: #0284c7;
    color: white;
    border-color: #7dd3fc;
}

div[data-baseweb="select"] > div {
    background-color: #1e293b !important;
    color: white !important;
    border: 1px solid var(--border) !important;
    border-radius: 12px !important;
}

input, textarea {
    background-color: #1e293b !important;
    color: white !important;
    border: 1px solid var(--border) !important;
    border-radius: 12px !important;
}

[data-testid="stDataFrame"] {
    border: 1px solid var(--border);
    border-radius: 14px;
}

hr {
    border-color: var(--border);
}

/* Make Plotly containers easier to read */
.js-plotly-plot .plotly {
    border-radius: 16px;
}

/* Mobile-first improvements */
@media (max-width: 768px) {
    .block-container {
        padding-left: 0.75rem;
        padding-right: 0.75rem;
        padding-top: 0.75rem;
    }

    h1 {
        font-size: 1.65rem !important;
        line-height: 1.15 !important;
    }

    h2 {
        font-size: 1.35rem !important;
    }

    h3 {
        font-size: 1.15rem !important;
    }

    .card {
        padding: 14px;
        border-radius: 14px;
    }

    [data-testid="stMetric"] {
        padding: 12px;
        border-radius: 13px;
    }

    [data-testid="stMetricValue"] {
        font-size: 1.25rem !important;
    }

    [data-testid="stMetricLabel"] {
        font-size: 0.82rem !important;
    }

    .small {
        font-size: 0.85rem;
    }

    .stButton > button {
        width: 100%;
        padding: 0.7rem 1rem;
        font-size: 1rem;
    }
}

/* --- PRO POLISH PATCH: stronger readability PC/mobile --- */
.status-live {
    display:inline-block;
    padding: 4px 10px;
    border-radius: 999px;
    background: rgba(34,197,94,0.15);
    border: 1px solid rgba(34,197,94,0.45);
    color: #86efac !important;
    font-weight: 900;
}
.status-danger {
    display:inline-block;
    padding: 4px 10px;
    border-radius: 999px;
    background: rgba(239,68,68,0.15);
    border: 1px solid rgba(239,68,68,0.45);
    color: #fecaca !important;
    font-weight: 900;
}
.rsi-box {
    background: linear-gradient(180deg, #111827 0%, #020617 100%);
    border: 1px solid #475569;
    border-radius: 18px;
    padding: 16px;
    margin: 12px 0;
}
.card, div[data-testid="stMetric"] {
    border-color: #475569 !important;
}
.small, .muted, caption {
    color: #cbd5e1 !important;
}
@media (max-width: 768px) {
    .block-container {
        max-width: 100% !important;
    }
}


/* --- RSI BOX PATCH --- */
.rsi-box {
    background: linear-gradient(180deg, #111827 0%, #020617 100%) !important;
    border: 1px solid #475569 !important;
    border-radius: 18px !important;
    padding: 18px !important;
    margin: 14px 0 18px 0 !important;
    box-shadow: 0 8px 22px rgba(0,0,0,0.24) !important;
}
.rsi-title {
    font-size: 1.15rem !important;
    font-weight: 900 !important;
    color: #f8fafc !important;
    margin-bottom: 6px !important;
}
.rsi-value {
    font-size: 2rem !important;
    font-weight: 900 !important;
    color: #ffffff !important;
}
.rsi-status-good { color: #22c55e !important; font-weight: 900 !important; }
.rsi-status-mid { color: #f59e0b !important; font-weight: 900 !important; }
.rsi-status-bad { color: #ef4444 !important; font-weight: 900 !important; }


/* --- Signal Engine v1 explanation polish --- */
div[data-testid="stAlert"] {
    border-radius: 14px !important;
}


/* --- TOP PICKS ACTION CARDS V2 --- */
.action-chip-row {
    display:flex;
    flex-wrap:wrap;
    gap:7px;
    margin-top:8px;
    margin-bottom:6px;
}
.action-chip {
    display:inline-block;
    padding:5px 10px;
    border-radius:999px;
    font-size:0.78rem;
    font-weight:900;
    border:1px solid rgba(255,255,255,0.20);
    line-height:1.2;
}
.action-buy {
    color:#bbf7d0 !important;
    background:rgba(34,197,94,0.16);
    border-color:rgba(34,197,94,0.5);
}
.action-hold {
    color:#fde68a !important;
    background:rgba(245,158,11,0.16);
    border-color:rgba(245,158,11,0.5);
}
.action-sell {
    color:#fecaca !important;
    background:rgba(239,68,68,0.18);
    border-color:rgba(239,68,68,0.55);
}
.action-info {
    color:#bae6fd !important;
    background:rgba(56,189,248,0.10);
    border-color:rgba(56,189,248,0.35);
}
.action-explain {
    color:#cbd5e1 !important;
    font-size:0.82rem;
    margin-top:4px;
}


/* --- READABLE INSIDER / ANALYST / EARNINGS CARDS V1 --- */
.info-card-grid {
    display: grid;
    grid-template-columns: repeat(3, minmax(220px, 1fr));
    gap: 14px;
    margin: 12px 0 18px 0;
}
.info-card-big {
    background: rgba(15, 23, 42, 0.82);
    border: 1px solid rgba(148, 163, 184, 0.38);
    border-radius: 16px;
    padding: 16px 18px;
    min-height: 142px;
}
.info-card-title {
    color: #f8fafc !important;
    font-size: 1.05rem;
    font-weight: 900;
    margin-bottom: 10px;
}
.info-card-main {
    color: #ffffff !important;
    font-size: 1.55rem;
    font-weight: 950;
    line-height: 1.2;
    margin: 8px 0;
}
.info-card-sub {
    color: #cbd5e1 !important;
    font-size: 0.78rem;
    line-height: 1.45;
    margin-top: 8px;
}
.info-card-small {
    color: #94a3b8 !important;
    font-size: 0.86rem;
    line-height: 1.35;
    margin-top: 8px;
}
.info-positive {
    color: #86efac !important;
}
.info-warning {
    color: #fde68a !important;
}
.info-negative {
    color: #fecaca !important;
}
@media (max-width: 900px) {
    .info-card-grid {
        grid-template-columns: 1fr;
    }
    .info-card-main {
        font-size: 1.35rem;
    }
}


/* --- READABLE INSIDER CARDS V2 --- */
.info-mini-card {
    background: rgba(15, 23, 42, 0.92);
    border: 1px solid rgba(148, 163, 184, 0.45);
    border-radius: 16px;
    padding: 16px 18px;
    min-height: 178px;
    margin-bottom: 12px;
}
.info-mini-title {
    color: #f8fafc !important;
    font-size: 1.05rem;
    font-weight: 900;
    margin-bottom: 10px;
}
.info-mini-main {
    color: #ffffff !important;
    font-size: 1.35rem;
    font-weight: 950;
    line-height: 1.25;
    margin: 7px 0;
}
.info-mini-sub {
    color: #cbd5e1 !important;
    font-size: 0.78rem;
    line-height: 1.45;
}
.info-mini-small {
    color: #94a3b8 !important;
    font-size: 0.78rem;
    line-height: 1.35;
    margin-top: 8px;
}
.info-positive { color: #86efac !important; }
.info-warning { color: #fde68a !important; }
.info-negative { color: #fecaca !important; }




/* --- MACD INFO BOX V1 --- */
.macd-explain-box {
    background: rgba(15, 23, 42, 0.88);
    border: 1px solid rgba(148, 163, 184, 0.38);
    border-radius: 14px;
    padding: 12px 14px;
    margin: 8px 0 18px 0;
    color: #cbd5e1 !important;
    font-size: 0.92rem;
    line-height: 1.45;
}
.macd-explain-box b {
    color: #f8fafc !important;
}


/* --- GRAPH EXPLANATION BOXES V1 --- */
.graph-explain-box {
    background: linear-gradient(135deg, rgba(8,47,73,.72), rgba(15,23,42,.94));
    border: 1px solid rgba(125, 211, 252, 0.42);
    border-radius: 14px;
    padding: 13px 16px;
    margin: 14px 0 22px 0;
    color: #dbeafe !important;
    font-size: 0.92rem;
    line-height: 1.55;
    max-width: 980px;
    overflow-wrap: break-word;
}
.graph-explain-box b {
    color: #e0f2fe !important;
}


/* --- DARK SELECTBOX DROPDOWN V1 --- */
div[data-baseweb="popover"] {
    background: #0f172a !important;
}
div[data-baseweb="popover"] div[role="listbox"] {
    background: #0f172a !important;
    border: 1px solid rgba(148,163,184,0.45) !important;
    color: #f8fafc !important;
}
div[data-baseweb="popover"] div[role="option"] {
    color: #f8fafc !important;
    background: #0f172a !important;
    font-weight: 800 !important;
}
div[data-baseweb="popover"] div[role="option"]:hover {
    background: #1e293b !important;
    color: #ffffff !important;
}


/* --- SELECTBOX VISIBILITY FIX V1 --- */
/* Closed select field */
div[data-baseweb="select"] > div {
    background-color: #1e293b !important;
    color: #f8fafc !important;
    border-color: rgba(148, 163, 184, 0.55) !important;
}

div[data-baseweb="select"] span,
div[data-baseweb="select"] div,
div[data-baseweb="select"] input {
    color: #f8fafc !important;
    -webkit-text-fill-color: #f8fafc !important;
}

/* Dropdown popover */
div[data-baseweb="popover"],
div[data-baseweb="popover"] > div,
div[data-baseweb="menu"],
ul[role="listbox"],
div[role="listbox"] {
    background-color: #0f172a !important;
    color: #f8fafc !important;
    border: 1px solid rgba(148, 163, 184, 0.45) !important;
}

/* Options */
li[role="option"],
div[role="option"] {
    background-color: #0f172a !important;
    color: #f8fafc !important;
    -webkit-text-fill-color: #f8fafc !important;
    font-weight: 800 !important;
    font-size: 1rem !important;
}

/* Option text descendants */
li[role="option"] *,
div[role="option"] * {
    color: #f8fafc !important;
    -webkit-text-fill-color: #f8fafc !important;
}

/* Hover / highlighted option */
li[role="option"]:hover,
div[role="option"]:hover,
li[role="option"][aria-selected="true"],
div[role="option"][aria-selected="true"] {
    background-color: #334155 !important;
    color: #ffffff !important;
    -webkit-text-fill-color: #ffffff !important;
}

/* Streamlit virtualized menu fallback */
[data-testid="stSelectboxVirtualDropdown"] {
    background-color: #0f172a !important;
    color: #f8fafc !important;
}

[data-testid="stSelectboxVirtualDropdown"] * {
    color: #f8fafc !important;
    -webkit-text-fill-color: #f8fafc !important;
}

/* Popover content fallback */
[data-baseweb="popover"] [role="option"] span,
[data-baseweb="popover"] [role="option"] div {
    color: #f8fafc !important;
    -webkit-text-fill-color: #f8fafc !important;
}


/* --- SIDEBAR STRUCTURE V2 --- */
/* GRAPH_SIDEBAR_POLISH_V1
/* SIDEBAR_MARKET_PILLS_FIX_V2
/* SIDEBAR_ALERTS_LAYOUT_V1 */ */ */
.sidebar-status-card {
    border-radius: 9px;
    padding: 7px 7px;
    margin: 4px 0;
    line-height: 1.15;
    border: 1px solid rgba(148, 163, 184, 0.25);
}
.sidebar-status-card.open {
    background: rgba(34, 197, 94, 0.12);
    border-color: rgba(34, 197, 94, 0.45);
}
.sidebar-status-card.closed {
    background: rgba(239, 68, 68, 0.12);
    border-color: rgba(239, 68, 68, 0.45);
}
.sidebar-status-card.paused {
    background: rgba(245, 158, 11, 0.13);
    border-color: rgba(245, 158, 11, 0.45);
}
.sidebar-status-name {
    color: #ffffff !important;
    font-weight: 900;
    font-size: 0.84rem;
}
.sidebar-status-main {
    font-weight: 900;
    font-size: 0.70rem;
    margin-top: 2px;
}
.sidebar-status-main.open {
    color: #86efac !important;
}
.sidebar-status-main.closed {
    color: #fecaca !important;
}
.sidebar-status-reason {
    color: #ff6b6b !important;
    font-weight: 900;
    font-size: 0.76rem;
    margin-top: 2px;
}


/* SIDEBAR_MARKET_PILLS_FIX_V2 */
.market-pill-row {
    display: flex;
    flex-direction: row;
    gap: 5px;
    width: 100%;
    margin: 6px 0 10px 0;
    align-items: stretch;
}
.market-pill {
    flex: 1 1 0;
    min-width: 0;
    box-sizing: border-box;
    border-radius: 9px;
    padding: 5px 4px;
    line-height: 1.05;
    overflow: hidden;
    min-height: 24px;
    border: 1px solid rgba(148,163,184,0.28);
    background: rgba(15,23,42,0.84);
}
.market-pill.open {
    background: rgba(6,78,59,0.42);
    border-color: rgba(34,197,94,0.55);
}
.market-pill.closed {
    background: rgba(76,5,25,0.58);
    border-color: rgba(248,113,113,0.65);
}
.market-pill-name {
    font-size: 0.64rem;
    font-weight: 950;
    color: #f8fafc;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
.market-pill-main {
    font-size: 0.63rem;
    font-weight: 900;
    margin-top: 3px;
}
.market-pill-main.open {
    color: #86efac;
}
.market-pill-main.closed {
    color: #fecaca;
}
.market-pill-reason {
    font-size: 0.60rem;
    font-weight: 850;
    color: #fca5a5;
    margin-top: 2px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}

.sidebar-small-note {
    color: #94a3b8 !important;
    font-size: 0.78rem;
    line-height: 1.35;
    margin-bottom: 8px;
}


/* SIDEBAR_ALERTS_LAYOUT_V1 */
.sidebar-tight-hr {
    margin: 10px 0 10px 0;
    border-top: 1px solid rgba(148,163,184,0.15);
}
.alert-status-pill {
    border-radius: 12px;
    padding: 8px 9px;
    margin: 6px 0;
    border: 1px solid rgba(148,163,184,0.22);
    background: rgba(15,23,42,0.72);
    line-height: 1.15;
}
.alert-status-pill.ok {
    border-color: rgba(34,197,94,0.55);
    background: rgba(6,78,59,0.34);
}
.alert-status-pill.bad {
    border-color: rgba(248,113,113,0.60);
    background: rgba(76,5,25,0.48);
}
.alert-status-title {
    font-size: 0.82rem;
    color: #f8fafc;
    font-weight: 950;
}
.alert-status-sub {
    font-size: 0.70rem;
    color: #cbd5e1;
    margin-top: 2px;
}


/* --- V12 PRO DARK UI STANDARD (tasks 11-15,18,20-23) --- */
:root {
    --pro-panel: #0f172a;
    --pro-panel-2: #111827;
    --pro-panel-3: #1e293b;
    --pro-text: #f8fafc;
    --pro-muted: #cbd5e1;
    --pro-border: rgba(148,163,184,0.38);
    --pro-blue: #38bdf8;
}
button, .stButton > button, [data-testid="stFormSubmitButton"] button {
    width: auto !important;
    max-width: 100% !important;
    background: linear-gradient(180deg, #0ea5e9 0%, #0369a1 100%) !important;
    color: #ffffff !important;
    -webkit-text-fill-color: #ffffff !important;
    border: 1px solid rgba(125,211,252,0.72) !important;
    border-radius: 12px !important;
    font-weight: 950 !important;
    min-height: 38px !important;
    box-shadow: 0 6px 16px rgba(2,132,199,0.20) !important;
}
button:hover, .stButton > button:hover, [data-testid="stFormSubmitButton"] button:hover {
    background: linear-gradient(180deg, #38bdf8 0%, #0284c7 100%) !important;
    color: #ffffff !important;
    -webkit-text-fill-color: #ffffff !important;
    border-color: #bae6fd !important;
}
button *, .stButton > button *, [data-testid="stFormSubmitButton"] button * {
    color: #ffffff !important;
    -webkit-text-fill-color: #ffffff !important;
    opacity: 1 !important;
}
[data-testid="stExpander"] details,
div[data-testid="stExpander"] details,
section[data-testid="stSidebar"] details {
    background: rgba(15,23,42,0.74) !important;
    border: 1px solid var(--pro-border) !important;
    border-radius: 14px !important;
    overflow: hidden !important;
    box-shadow: 0 8px 20px rgba(0,0,0,0.16) !important;
}
[data-testid="stExpander"] summary,
div[data-testid="stExpander"] summary,
section[data-testid="stSidebar"] details > summary {
    background: linear-gradient(180deg, rgba(30,41,59,0.98), rgba(15,23,42,0.98)) !important;
    color: var(--pro-text) !important;
    -webkit-text-fill-color: var(--pro-text) !important;
    border-bottom: 1px solid rgba(148,163,184,0.22) !important;
    min-height: 38px !important;
    padding-top: 0.36rem !important;
    padding-bottom: 0.36rem !important;
    font-weight: 950 !important;
}
[data-testid="stExpander"] summary:hover,
div[data-testid="stExpander"] summary:hover,
section[data-testid="stSidebar"] details > summary:hover {
    background: linear-gradient(180deg, rgba(51,65,85,0.98), rgba(30,41,59,0.98)) !important;
}
[data-testid="stExpander"] summary *,
div[data-testid="stExpander"] summary *,
section[data-testid="stSidebar"] details > summary * {
    color: var(--pro-text) !important;
    -webkit-text-fill-color: var(--pro-text) !important;
    opacity: 1 !important;
}
[data-testid="stExpander"] [data-testid="stExpanderDetails"],
div[data-testid="stExpander"] [data-testid="stExpanderDetails"] {
    background: rgba(2,6,23,0.42) !important;
}
input, textarea, [data-testid="stTextInput"] input, [data-testid="stTextArea"] textarea, [data-testid="stNumberInput"] input {
    caret-color: var(--pro-blue) !important;
    background: rgba(15,23,42,0.96) !important;
    color: var(--pro-text) !important;
    -webkit-text-fill-color: var(--pro-text) !important;
    border: 1px solid rgba(148,163,184,0.45) !important;
    border-radius: 11px !important;
    font-weight: 850 !important;
}
input:focus, textarea:focus, [data-testid="stTextInput"] input:focus, [data-testid="stTextArea"] textarea:focus, [data-testid="stNumberInput"] input:focus {
    outline: none !important;
    border-color: rgba(56,189,248,0.96) !important;
    box-shadow: 0 0 0 2px rgba(56,189,248,0.22) !important;
}
[data-testid="stNumberInput"] button {
    background: rgba(30,41,59,0.96) !important;
    border-color: rgba(148,163,184,0.45) !important;
    color: var(--pro-text) !important;
    min-height: 32px !important;
}
[data-baseweb="select"] > div,
div[data-baseweb="select"] > div {
    background: rgba(15,23,42,0.96) !important;
    color: var(--pro-text) !important;
    -webkit-text-fill-color: var(--pro-text) !important;
    border: 1px solid rgba(148,163,184,0.45) !important;
    border-radius: 11px !important;
    min-height: 38px !important;
}
div[data-baseweb="popover"], div[data-baseweb="popover"] * {
    color: var(--pro-text) !important;
    -webkit-text-fill-color: var(--pro-text) !important;
}
div[data-baseweb="popover"] ul {
    background: #0f172a !important;
    border: 1px solid rgba(148,163,184,0.40) !important;
    border-radius: 12px !important;
}
div[data-baseweb="popover"] li[aria-selected="true"], div[data-baseweb="popover"] li:hover {
    background: rgba(56,189,248,0.18) !important;
}
[data-testid="stTextArea"] textarea {
    min-height: 58px !important;
}
[data-testid="stCheckbox"] label, [data-testid="stCheckbox"] p, [data-testid="stCheckbox"] span {
    white-space: normal !important;
    word-break: normal !important;
    overflow-wrap: normal !important;
    color: var(--pro-text) !important;
    -webkit-text-fill-color: var(--pro-text) !important;
}
.pro-dirty-status {
    display:inline-block;
    padding: 5px 9px;
    border-radius: 999px;
    border:1px solid rgba(251,191,36,0.45);
    background:rgba(120,53,15,0.28);
    color:#fde68a !important;
    font-size:0.76rem;
    font-weight:900;
    margin: 4px 0 8px 0;
}
.pro-clean-status {
    display:inline-block;
    padding: 5px 9px;
    border-radius: 999px;
    border:1px solid rgba(34,197,94,0.45);
    background:rgba(22,101,52,0.28);
    color:#bbf7d0 !important;
    font-size:0.76rem;
    font-weight:900;
    margin: 4px 0 8px 0;
}
@media (max-width: 760px) {
    [data-testid="stExpander"] summary, div[data-testid="stExpander"] summary, section[data-testid="stSidebar"] details > summary { min-height: 42px !important; }
    [data-testid="stTextArea"] textarea { min-height: 74px !important; }
    .block-container { padding-left: 0.65rem !important; padding-right: 0.65rem !important; }
}


/* --- V14 FIX: diskrete hjelpeikoner og mørke tooltips (oppgave 28/32) --- */
/* Den generelle button-stilen i appen skal ikke gjøre Streamlit sine ?-hjelpeikoner blå/store. */
[data-testid="stTooltipIcon"],
[data-testid="stTooltipIcon"] *,
button[aria-label="Help"],
button[aria-label="help"],
button[title="View more"],
button[title="help"] {
    background: transparent !important;
    background-color: transparent !important;
    border: 0 !important;
    box-shadow: none !important;
    color: #94a3b8 !important;
    -webkit-text-fill-color: #94a3b8 !important;
    min-height: 18px !important;
    width: 18px !important;
    height: 18px !important;
    padding: 0 !important;
    margin: 0 0 0 4px !important;
    border-radius: 999px !important;
    opacity: 0.76 !important;
}
[data-testid="stTooltipIcon"] svg,
button[aria-label="Help"] svg,
button[aria-label="help"] svg {
    width: 14px !important;
    height: 14px !important;
    fill: #94a3b8 !important;
    color: #94a3b8 !important;
}
[data-testid="stTooltipIcon"]:hover,
button[aria-label="Help"]:hover,
button[aria-label="help"]:hover {
    opacity: 1 !important;
    background: rgba(148,163,184,0.12) !important;
}
div[data-baseweb="tooltip"],
div[role="tooltip"],
[data-testid="stTooltipContent"] {
    background: #111827 !important;
    color: #e2e8f0 !important;
    -webkit-text-fill-color: #e2e8f0 !important;
    border: 1px solid rgba(148,163,184,0.38) !important;
    border-radius: 10px !important;
    box-shadow: 0 12px 28px rgba(0,0,0,0.38) !important;
    max-width: 320px !important;
    font-weight: 750 !important;
}
div[data-baseweb="tooltip"] *,
div[role="tooltip"] *,
[data-testid="stTooltipContent"] * {
    background: transparent !important;
    color: #e2e8f0 !important;
    -webkit-text-fill-color: #e2e8f0 !important;
}

/* Kompakt Trading engine v14 */
.trading-engine-compact {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px;
    background: rgba(15,23,42,0.88);
    border: 1px solid rgba(148,163,184,0.38);
    border-radius: 14px;
    padding: 6px 8px;
    margin: 8px 0 8px 0;
}
.trading-engine-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 5px 9px;
    border-radius: 999px;
    background: rgba(34,197,94,0.13);
    border: 1px solid rgba(34,197,94,0.36);
    color: #d1fae5 !important;
    font-weight: 950;
}
.trading-engine-muted { color: #cbd5e1 !important; font-weight: 850; }
.trading-engine-value { color: #ffffff !important; font-weight: 950; }
.trading-engine-details {
    background: rgba(15,23,42,0.62);
    border: 1px solid rgba(148,163,184,0.22);
    border-radius: 12px;
    padding: 8px 10px;
    margin: 6px 0 12px 0;
    color: #cbd5e1 !important;
    font-size: 0.90rem;
}



/* --- V14.6 tasks 51-54: faktisk visningsmodus, mobil-komprimering og kontrollsenter --- */
:root {
    --compact-card-pad: 8px 10px;
    --compact-card-radius: 12px;
}
.compact-stat-grid {
    display:grid;
    grid-template-columns: repeat(4, minmax(0,1fr));
    gap:8px;
    margin:8px 0 10px 0;
}
.compact-stat-card {
    background: rgba(15,23,42,0.78);
    border:1px solid rgba(148,163,184,0.28);
    border-radius: var(--compact-card-radius);
    padding: var(--compact-card-pad);
    min-height:54px;
}
.compact-stat-label {
    color:#cbd5e1 !important;
    font-size:0.72rem;
    font-weight:850;
    line-height:1.05;
    margin-bottom:3px;
}
.compact-stat-value {
    color:#f8fafc !important;
    font-size:1.08rem;
    font-weight:950;
    line-height:1.12;
    word-break:normal;
}
.compact-stat-delta {
    display:inline-block;
    margin-top:4px;
    color:#86efac !important;
    font-size:0.74rem;
    font-weight:900;
}
.compact-stat-delta.neg { color:#fecaca !important; }
.view-mode-status {
    border:1px solid rgba(56,189,248,0.30);
    background:rgba(14,165,233,0.10);
    color:#dff6ff !important;
    border-radius:999px;
    padding:5px 9px;
    font-size:0.76rem;
    font-weight:900;
    margin:4px 0 8px 0;
}
.control-center-status {
    border:1px solid rgba(148,163,184,0.28);
    background:rgba(15,23,42,0.76);
    border-radius:14px;
    padding:8px 10px;
    margin:6px 0 8px 0;
    color:#e2e8f0 !important;
    font-size:0.78rem;
    line-height:1.35;
}
.status-dot { display:inline-block; width:9px; height:9px; border-radius:999px; margin-right:5px; vertical-align:middle; }
.status-dot.green { background:#22c55e; box-shadow:0 0 10px rgba(34,197,94,0.55); }
.status-dot.red { background:#ef4444; box-shadow:0 0 10px rgba(239,68,68,0.55); }
.status-dot.yellow { background:#facc15; box-shadow:0 0 10px rgba(250,204,21,0.45); }
.auto-status-badge {
    display:inline-flex;
    align-items:center;
    gap:6px;
    padding:6px 9px;
    border-radius:999px;
    font-weight:950;
    font-size:0.84rem;
    margin-bottom:6px;
}
.auto-status-badge.on { background:rgba(22,101,52,0.34); border:1px solid rgba(34,197,94,0.55); color:#bbf7d0 !important; }
.auto-status-badge.off { background:rgba(127,29,29,0.34); border:1px solid rgba(239,68,68,0.55); color:#fecaca !important; }
@media (max-width: 900px) {
    .compact-stat-grid { grid-template-columns: repeat(2, minmax(0,1fr)); gap:6px; }
    .compact-stat-card { min-height:44px; padding:6px 8px; border-radius:10px; }
    .compact-stat-label { font-size:0.66rem; }
    .compact-stat-value { font-size:0.94rem; }
    [data-testid="stMetric"] {
        min-height:44px !important;
        padding:6px 8px !important;
        border-radius:10px !important;
        margin-bottom:4px !important;
    }
    [data-testid="stMetricLabel"] { font-size:0.66rem !important; line-height:1.05 !important; }
    [data-testid="stMetricValue"] { font-size:0.98rem !important; line-height:1.08 !important; }
    [data-testid="stMetricDelta"] { font-size:0.68rem !important; }
    .stButton > button, section[data-testid="stSidebar"] .stButton > button, section[data-testid="stSidebar"] button {
        min-height:42px !important;
        padding:0.36rem 0.65rem !important;
        border-radius:12px !important;
        font-size:0.90rem !important;
        line-height:1.15 !important;
        box-shadow:0 6px 14px rgba(14,165,233,0.18) !important;
    }
    section[data-testid="stSidebar"] h1, section[data-testid="stSidebar"] h2, section[data-testid="stSidebar"] h3 {
        font-size:1.05rem !important;
        line-height:1.15 !important;
        margin:0.45rem 0 0.35rem 0 !important;
    }
    section[data-testid="stSidebar"] p, section[data-testid="stSidebar"] label, section[data-testid="stSidebar"] span {
        font-size:0.88rem !important;
        line-height:1.22 !important;
    }
    section[data-testid="stSidebar"] details > summary {
        min-height:36px !important;
        padding:6px 8px !important;
        font-size:0.90rem !important;
    }
    section[data-testid="stSidebar"] [data-testid="stNumberInput"] input,
    section[data-testid="stSidebar"] [data-testid="stTextInput"] input,
    section[data-testid="stSidebar"] [data-testid="stSelectbox"] input,
    section[data-testid="stSidebar"] textarea {
        min-height:38px !important;
        font-size:0.88rem !important;
        padding:6px 8px !important;
    }
    [data-testid="stVerticalBlockBorderWrapper"] {
        padding:6px !important;
        border-radius:12px !important;
    }
}

/* Paper Trading justeringer v14 */
.paper-edit-card {
    background: rgba(15,23,42,0.72);
    border: 1px solid rgba(148,163,184,0.32);
    border-radius: 14px;
    padding: 6px 8px;
    margin: 6px 0 10px 0;
}

/* --- V14.7: kompakt header, sentral auto trading, watchlist og sterk mobil-komprimering --- */
.top-app-header {
    display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap;
    padding:6px 0 8px 0; margin:0 0 6px 0; border-bottom:1px solid rgba(148,163,184,0.16);
}
.top-app-title { color:#f8fafc !important; font-size:1.24rem; font-weight:950; letter-spacing:-0.02em; line-height:1.1; }
.top-app-status { display:flex; align-items:center; justify-content:flex-end; gap:6px; flex-wrap:wrap; }
.top-chip {
    display:inline-flex; align-items:center; gap:5px; padding:5px 8px; border-radius:999px;
    border:1px solid rgba(148,163,184,0.24); background:rgba(15,23,42,0.70);
    color:#e2e8f0 !important; font-size:0.74rem; font-weight:900; white-space:nowrap;
}
.top-chip.green { border-color:rgba(34,197,94,0.42); background:rgba(22,101,52,0.24); color:#bbf7d0 !important; }
.top-chip.red { border-color:rgba(239,68,68,0.44); background:rgba(127,29,29,0.24); color:#fecaca !important; }
.top-chip.yellow { border-color:rgba(250,204,21,0.44); background:rgba(113,63,18,0.24); color:#fef3c7 !important; }
.top-quick-row { margin:2px 0 6px 0; padding:6px 8px; border-radius:12px; background:rgba(15,23,42,0.38); border:1px solid rgba(148,163,184,0.14); }
.watchlist-compact {
    margin:8px 0 10px 0; padding:8px 10px; border-radius:12px; background:rgba(15,23,42,0.50);
    border:1px solid rgba(148,163,184,0.18);
}
.watchlist-row { display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap; }
.watchlist-title { color:#f8fafc !important; font-weight:950; font-size:1.05rem; line-height:1.1; }
.watchlist-meta { display:flex; gap:6px; flex-wrap:wrap; justify-content:flex-end; }
.watchlist-empty { color:#cbd5e1 !important; font-size:0.78rem; font-weight:850; padding:5px 8px; border-radius:999px; background:rgba(30,41,59,0.72); display:inline-flex; margin-top:6px; }
.control-center-status { font-size:0.88rem !important; line-height:1.45 !important; padding:10px 12px !important; }
.control-center-status b { font-size:0.92rem !important; }
.auto-command-card {
    background:rgba(15,23,42,0.78); border:1px solid rgba(148,163,184,0.28); border-radius:14px;
    padding:10px 12px; margin:8px 0 10px 0; color:#e2e8f0 !important;
}
.auto-command-title { display:flex; align-items:center; justify-content:space-between; gap:8px; font-weight:950; font-size:0.98rem; margin-bottom:7px; }
.auto-command-line { color:#cbd5e1 !important; font-size:0.80rem; font-weight:850; line-height:1.3; }
.auto-status-badge { font-size:0.90rem !important; padding:7px 10px !important; }
.compact-mobile-note { color:#94a3b8 !important; font-size:0.72rem; font-weight:800; }

@media (max-width: 900px) {
    .top-app-header { padding:4px 0 6px 0 !important; gap:6px; }
    .top-app-title { font-size:1.02rem !important; }
    .top-app-status { justify-content:flex-start; }
    .top-chip { font-size:0.66rem !important; padding:4px 6px !important; }
    .watchlist-compact { margin:6px 0 7px 0 !important; padding:7px 8px !important; }
    .watchlist-title { font-size:0.92rem !important; }
    .watchlist-empty { font-size:0.70rem !important; padding:4px 7px !important; }
    .mobile-control-center-note { font-size:0.78rem !important; line-height:1.25 !important; }
    [data-testid="stExpander"] details summary p { font-size:0.92rem !important; font-weight:900 !important; }
    [data-testid="stMetric"] { min-height:34px !important; padding:4px 7px !important; border-radius:10px !important; }
    [data-testid="stMetricLabel"] { font-size:0.62rem !important; line-height:1.0 !important; margin-bottom:0 !important; }
    [data-testid="stMetricValue"] { font-size:0.86rem !important; line-height:1.0 !important; }
    .compact-stat-card { min-height:34px !important; padding:5px 7px !important; border-radius:10px !important; }
    .compact-stat-label { font-size:0.60rem !important; }
    .compact-stat-value { font-size:0.82rem !important; }
    .stButton > button, section[data-testid="stSidebar"] .stButton > button {
        min-height:36px !important; padding:0.28rem 0.52rem !important; font-size:0.82rem !important; border-radius:10px !important;
    }
    section[data-testid="stSidebar"] [data-testid="stNumberInput"] input,
    section[data-testid="stSidebar"] [data-testid="stTextInput"] input,
    section[data-testid="stSidebar"] [data-testid="stSelectbox"] input,
    section[data-testid="stSidebar"] textarea { min-height:34px !important; font-size:0.80rem !important; }
}



/* --- V14.12: mobil/drawer cleanup, kontrollrad, bruker/børsstatus --- */
.control-center-wide {
    display:grid;
    grid-template-columns: minmax(220px,1.1fr) minmax(220px,1.25fr) minmax(220px,1.1fr) minmax(240px,1.4fr);
    gap:10px;
    align-items:stretch;
}
.control-info-block {
    background:rgba(15,23,42,0.72);
    border:1px solid rgba(148,163,184,0.26);
    border-radius:14px;
    padding:9px 11px;
    min-height:58px;
}
.control-info-title {
    font-size:0.78rem;
    color:#cbd5e1 !important;
    font-weight:950;
    margin-bottom:5px;
}
.mini-status-chip {
    display:inline-flex;
    align-items:center;
    gap:4px;
    margin:2px 4px 2px 0;
    padding:4px 7px;
    border-radius:999px;
    border:1px solid rgba(148,163,184,0.24);
    background:rgba(15,23,42,0.66);
    color:#e2e8f0 !important;
    font-size:0.72rem;
    font-weight:900;
    white-space:nowrap;
}
.mini-status-chip.green { border-color:rgba(34,197,94,0.42); background:rgba(22,101,52,0.20); color:#bbf7d0 !important; }
.mini-status-chip.red { border-color:rgba(239,68,68,0.44); background:rgba(127,29,29,0.20); color:#fecaca !important; }
.auto-control-help, .system-control-help {
    color:#94a3b8 !important;
    font-size:0.74rem;
    font-weight:800;
    margin:2px 0 5px 0;
}
.auto-control-separator { margin:5px 0 8px 0; border-top:1px solid rgba(148,163,184,0.12); }
.auth-compact-line { color:#cbd5e1 !important; font-size:0.78rem; font-weight:850; margin:1px 0 5px 0; }
.auth-session-details {
    background:rgba(15,23,42,0.55);
    border:1px solid rgba(148,163,184,0.22);
    border-radius:10px;
    padding:7px 9px;
    font-size:0.72rem;
    line-height:1.35;
}
.sidebar-section-title {
    color:#e5e7eb !important;
    font-size:.90rem !important;
    font-weight:950 !important;
    margin:.35rem 0 .45rem 0 !important;
}
.auth-sidebar-card {
    border:1px solid rgba(95,122,170,.34);
    background:rgba(8,16,34,.70);
    border-radius:12px;
    padding:.48rem .55rem;
    margin:.18rem 0 .42rem 0;
}
.auth-sidebar-title { font-size:.80rem; font-weight:950; color:#f8fafc; margin-bottom:.25rem; }
.auth-sidebar-user { display:flex; justify-content:space-between; gap:.35rem; font-size:.78rem; color:#e2e8f0; }
.auth-sidebar-user span { color:#94a3b8; font-size:.70rem; font-weight:850; }
.auth-remember-chip { display:inline-flex; align-items:center; gap:.25rem; border-radius:999px; padding:.18rem .42rem; margin-top:.35rem; font-size:.72rem; font-weight:900; border:1px solid rgba(148,163,184,.28); }
.auth-remember-chip.on { color:#bbf7d0; background:rgba(22,101,52,.22); border-color:rgba(34,197,94,.45); }
.auth-remember-chip.off { color:#fecaca; background:rgba(127,29,29,.22); border-color:rgba(239,68,68,.45); }
.auth-mini-heading { font-size:.74rem; color:#cbd5e1; font-weight:950; margin:.55rem 0 .18rem 0; }
.auth-user-list { display:flex; flex-direction:column; gap:.20rem; margin:.18rem 0 .35rem 0; }
.auth-user-row { display:flex; justify-content:space-between; align-items:center; gap:.35rem; padding:.24rem .38rem; border:1px solid rgba(148,163,184,.18); border-radius:9px; background:rgba(15,23,42,.66); font-size:.70rem; }
.auth-dot { width:.52rem; height:.52rem; border-radius:999px; display:inline-block; background:#ef4444; box-shadow:0 0 8px rgba(239,68,68,.35); }
.auth-dot.on { background:#22c55e; box-shadow:0 0 8px rgba(34,197,94,.35); }

section[data-testid="stSidebar"] .stButton > button {
    min-height:32px !important;
    padding:0.24rem 0.50rem !important;
    font-size:0.78rem !important;
    border-radius:9px !important;
}
@media (max-width: 900px) {
    .control-center-wide { grid-template-columns: 1fr; gap:7px; }
    .control-info-block { padding:8px 9px; min-height:auto; }
    .mini-status-chip { font-size:0.68rem; padding:3px 6px; }
    .top-app-status { gap:5px; }
}



/* --- V15: kontrollert layout/state cleanup --- */
@media (min-width: 1100px) {
    .block-container {
        max-width: none !important;
        padding-left: 0.25rem !important;
        padding-right: 0.35rem !important;
    }
    section[data-testid="stSidebar"] {
        width: 190px !important;
        min-width: 190px !important;
    }
    section[data-testid="stSidebar"] > div:first-child {
        padding-left: 0.35rem !important;
        padding-right: 0.35rem !important;
    }
}
.v15-desktop-status-strip {
    display:grid;
    grid-template-columns: 1.1fr 1.1fr 1.1fr 1.5fr;
    gap:8px;
    align-items:stretch;
    margin:4px 0 8px 0;
}
.v15-status-block {
    background:rgba(15,23,42,0.56);
    border:1px solid rgba(148,163,184,0.20);
    border-radius:12px;
    padding:7px 9px;
    min-height:42px;
}
.v15-status-title {
    color:#cbd5e1 !important;
    font-size:0.70rem;
    font-weight:950;
    margin-bottom:3px;
    line-height:1.0;
}
.v15-auto-controls-wrap {
    display:flex;
    align-items:center;
    gap:7px;
    flex-wrap:wrap;
    margin:5px 0 6px 0;
}
.v15-inline-help {
    color:#94a3b8 !important;
    font-size:0.72rem;
    font-weight:800;
    margin:3px 0 4px 0;
}
.v15-section-sep {
    height:1px;
    background:rgba(148,163,184,0.12);
    margin:6px 0 8px 0;
}
/* Ikke vis PC-statusstrip på mobil; mobil bruker sidebar/drawer. */
@media (max-width: 900px) {
    .v15-desktop-status-strip { display:none !important; }
    .top-app-header { margin-top:0.25rem !important; }
}
/* Sidebaren skal være kompakt; ingen enorme blå knapper. */
section[data-testid="stSidebar"] .stButton > button,
section[data-testid="stSidebar"] [data-testid="stFormSubmitButton"] button {
    min-height:28px !important;
    padding:0.18rem 0.38rem !important;
    font-size:0.68rem !important;
    line-height:1.05 !important;
    border-radius:8px !important;
    box-shadow:0 2px 7px rgba(14,165,233,0.14) !important;
}
section[data-testid="stSidebar"] .stButton > button p,
section[data-testid="stSidebar"] [data-testid="stFormSubmitButton"] button p {
    font-size:0.68rem !important;
    line-height:1.05 !important;
}
section[data-testid="stSidebar"] h1,
section[data-testid="stSidebar"] h2,
section[data-testid="stSidebar"] h3 {
    margin-top:0.20rem !important;
    margin-bottom:0.18rem !important;
    font-size:0.98rem !important;
}
section[data-testid="stSidebar"] .element-container {
    margin-bottom:0.12rem !important;
}
section[data-testid="stSidebar"] hr {
    margin:0.35rem 0 !important;
}
</style>
""", unsafe_allow_html=True)


    # V14.8 / Oppgave 67-69: strammere desktop-layout, mørk topp og tydeligere status.
    st.markdown(
        """
    <style>
    header[data-testid="stHeader"] {
        background: rgba(15,23,42,0.0) !important;
        height: 0.25rem !important;
        min-height: 0.25rem !important;
    }
    [data-testid="stToolbar"], #MainMenu, footer { visibility: hidden !important; height: 0 !important; }
    .block-container {
        max-width: 1720px !important;
        padding-top: 0.25rem !important;
        padding-left: 0.75rem !important;
        padding-right: 0.75rem !important;
    }
    @media (min-width: 1200px) {
        section[data-testid="stSidebar"] {
            width: 235px !important;
            min-width: 235px !important;
        }
        .main .block-container,
        [data-testid="stAppViewContainer"] .block-container {
            padding-left: 0.85rem !important;
            padding-right: 0.85rem !important;
        }
        div[data-testid="stHorizontalBlock"] { gap: 0.65rem !important; }
    }
    .top-app-header {
        padding: 3px 0 5px 0 !important;
        margin-bottom: 4px !important;
        border-bottom: 1px solid rgba(148,163,184,0.22) !important;
    }
    .top-app-title { font-size: 1.06rem !important; line-height: 1.05 !important; }
    .top-chip { font-size: 0.82rem !important; padding: 5px 9px !important; }
    .update-debug-line {
        display:inline-flex; align-items:center; gap:6px; flex-wrap:wrap;
        margin: 2px 0 6px 0; padding: 5px 8px;
        border-radius: 999px; border:1px solid rgba(148,163,184,0.22);
        background:rgba(15,23,42,0.62); color:#cbd5e1 !important;
        font-size:0.78rem; font-weight:850;
    }
    .pending-changes-box {
        margin: 4px 0 8px 0; padding: 7px 10px; border-radius: 12px;
        background: rgba(120,53,15,0.22); border: 1px solid rgba(251,191,36,0.38);
        color:#fde68a !important; font-weight:900; font-size:0.84rem;
    }
    .panel-radio-label { color:#cbd5e1 !important; font-size:0.78rem; font-weight:800; margin-top:3px; }
    </style>
    """,
        unsafe_allow_html=True,
    )


    # V14.9 / Oppgave 67B og 75: strammere desktop-layout og kompakte sideknapper.
    st.markdown(
        """
    <style>
    @media (min-width: 1100px) {
        [data-testid="stAppViewContainer"] .main .block-container,
        .main .block-container,
        .block-container {
            max-width: none !important;
            width: 100% !important;
            padding-left: 0.35rem !important;
            padding-right: 0.55rem !important;
        }
        section[data-testid="stSidebar"] {
            width: 205px !important;
            min-width: 205px !important;
        }
        section[data-testid="stSidebar"] > div:first-child {
            padding-left: 0.45rem !important;
            padding-right: 0.45rem !important;
        }
        [data-testid="stAppViewContainer"] {
            gap: 0 !important;
        }
        div[data-testid="stHorizontalBlock"] {
            gap: 0.45rem !important;
        }
    }
    section[data-testid="stSidebar"] .stButton > button,
    section[data-testid="stSidebar"] [data-testid="stFormSubmitButton"] button {
        min-height: 30px !important;
        padding: 0.22rem 0.42rem !important;
        font-size: 0.70rem !important;
        line-height: 1.05 !important;
        border-radius: 9px !important;
        box-shadow: 0 3px 9px rgba(2,132,199,0.18) !important;
        white-space: nowrap !important;
    }
    section[data-testid="stSidebar"] .stButton > button p,
    section[data-testid="stSidebar"] [data-testid="stFormSubmitButton"] button p {
        white-space: nowrap !important;
        overflow: hidden !important;
        text-overflow: ellipsis !important;
        font-size: 0.70rem !important;
        line-height: 1.05 !important;
    }
    section[data-testid="stSidebar"] .stButton { margin-bottom: 0.22rem !important; }
    section[data-testid="stSidebar"] .element-container { margin-bottom: 0.18rem !important; }
    section[data-testid="stSidebar"] h1,
    section[data-testid="stSidebar"] h2,
    section[data-testid="stSidebar"] h3 {
        margin-top: 0.35rem !important;
        margin-bottom: 0.25rem !important;
    }
    section[data-testid="stSidebar"] p,
    section[data-testid="stSidebar"] label,
    section[data-testid="stSidebar"] span {
        font-size: 0.78rem !important;
    }
    section[data-testid="stSidebar"] [data-testid="stNumberInput"] input,
    section[data-testid="stSidebar"] [data-testid="stTextInput"] input,
    section[data-testid="stSidebar"] [data-testid="stSelectbox"] input,
    section[data-testid="stSidebar"] textarea {
        min-height: 30px !important;
        font-size: 0.76rem !important;
    }
    section[data-testid="stSidebar"] details > summary {
        min-height: 30px !important;
        padding-top: 0.22rem !important;
        padding-bottom: 0.22rem !important;
    }
    </style>
    """,
        unsafe_allow_html=True,
    )


    # V15.1 / Oppgave 90-92: kompakt toppkontroll og mindre knapper.
    st.markdown(
        """
    <style>
    .top-market-status-row {
        display:flex; align-items:center; justify-content:flex-start; gap:5px; flex-wrap:wrap;
        min-height:30px; padding:2px 0 0 2px;
    }
    .top-market-label {
        color:#cbd5e1 !important; font-size:0.72rem; font-weight:950; margin-right:2px;
    }
    .market-help-inline {
        display:inline-flex; align-items:center; justify-content:center; width:18px; height:18px;
        border-radius:999px; border:1px solid rgba(148,163,184,0.24); color:#94a3b8 !important;
        font-size:0.68rem; font-weight:950; background:rgba(15,23,42,0.62);
    }
    div[data-testid="stHorizontalBlock"] .stButton > button {
        min-height:30px !important;
        padding:0.22rem 0.46rem !important;
        border-radius:9px !important;
        font-size:0.76rem !important;
        line-height:1.05 !important;
        box-shadow:0 3px 10px rgba(14,165,233,0.18) !important;
        white-space:nowrap !important;
    }
    div[data-testid="stHorizontalBlock"] .stButton > button p {
        font-size:0.76rem !important; line-height:1.05 !important; white-space:nowrap !important;
    }
    .v15-inline-help { font-size:0.68rem !important; margin:2px 0 3px 0 !important; }
    @media (max-width: 900px) {
        .top-market-status-row { margin-top:4px; }
        div[data-testid="stHorizontalBlock"] .stButton > button {
            min-height:34px !important; font-size:0.78rem !important; padding:0.28rem 0.44rem !important;
        }
    }
    </style>
    """,
        unsafe_allow_html=True,
    )


    # V15.2 / Oppgave 93-98: ryddet topbar, én statuskilde, større tekst og tett Auto trading-gruppe.
    st.markdown(
        """
    <style>
    .v152-top-clean {
        justify-content:flex-start !important;
        padding:2px 0 4px 0 !important;
        margin-bottom:5px !important;
    }
    .v15-desktop-status-strip {
        grid-template-columns: 1.05fr 1.05fr 1.05fr 1.45fr !important;
        gap:7px !important;
        margin:3px 0 7px 0 !important;
    }
    .v15-status-block {
        padding:8px 10px !important;
        min-height:48px !important;
        border-color:rgba(148,163,184,0.24) !important;
    }
    .v15-status-title {
        font-size:0.84rem !important;
        line-height:1.05 !important;
        margin-bottom:5px !important;
        color:#e2e8f0 !important;
    }
    .mini-status-chip {
        font-size:0.80rem !important;
        padding:5px 8px !important;
        margin:2px 5px 2px 0 !important;
    }
    .v15-inline-help {
        font-size:0.73rem !important;
        margin:2px 0 3px 0 !important;
    }
    div[data-testid="stHorizontalBlock"] .stButton > button {
        min-height:28px !important;
        padding:0.18rem 0.34rem !important;
        border-radius:8px !important;
        font-size:0.72rem !important;
        box-shadow:0 2px 7px rgba(14,165,233,0.16) !important;
    }
    div[data-testid="stHorizontalBlock"] .stButton > button p {
        font-size:0.72rem !important;
        line-height:1.02 !important;
    }
    .top-app-status, .top-market-status-row { display:none !important; }
    @media (max-width: 900px) {
        .v15-status-title { font-size:0.88rem !important; }
        .mini-status-chip { font-size:0.82rem !important; padding:5px 8px !important; }
        div[data-testid="stHorizontalBlock"] .stButton > button {
            min-height:32px !important;
            font-size:0.76rem !important;
            padding:0.22rem 0.38rem !important;
        }
    }
    </style>
    """,
        unsafe_allow_html=True,
    )


def inject_compact_view_styles() -> None:
    st.markdown(
        """
        <style>
        .block-container { padding-top: 0.75rem !important; }
        [data-testid="stMetric"] {
            padding: 8px 10px !important;
            border-radius: 12px !important;
            min-height: 58px !important;
            box-shadow: none !important;
        }
        [data-testid="stMetricLabel"] {
            font-size: 0.70rem !important;
            line-height: 1.05 !important;
            margin-bottom: 1px !important;
        }
        [data-testid="stMetricValue"] {
            font-size: 1.12rem !important;
            line-height: 1.05 !important;
        }
        div[data-testid="column"] { gap: 0.45rem !important; }
        .stAlert { padding: 0.55rem 0.75rem !important; }
        .trading-engine-compact { padding: 7px 9px !important; margin: 5px 0 !important; }
        .trading-engine-details { padding: 6px 8px !important; font-size: 0.80rem !important; }
        details { margin-bottom: 0.45rem !important; }
        details > summary { min-height: 32px !important; }
        .graph-explain-box { padding: 7px 9px !important; font-size: 0.76rem !important; }
        .compact-stat-grid { grid-template-columns: repeat(4, minmax(0,1fr)); gap:6px; }
        .compact-stat-card { min-height:44px; padding:6px 8px; }
        .compact-stat-value { font-size:0.98rem; }
        @media (max-width: 900px) {
            .compact-stat-grid { grid-template-columns: repeat(2, minmax(0,1fr)); }
            .stButton > button { min-height:40px !important; font-size:0.88rem !important; }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def inject_full_view_styles() -> None:
    st.markdown(
        """
        <style>
        .block-container { padding-top: 1.15rem !important; }
        [data-testid="stMetric"] { padding: 12px 14px !important; min-height: 72px !important; }
        [data-testid="stMetricValue"] { font-size: 1.32rem !important; }
        .ptw-control-panel-title { font-size: 1.24rem !important; margin-top:1.05rem !important; }
        .v18-dark-row { padding:.62rem .72rem !important; }
        details > summary { min-height: 42px !important; }
        .compact-stat-grid { grid-template-columns: repeat(5, minmax(0,1fr)); gap:10px; }
        .v18-full-extra, .full-only, [data-full-only="true"] { display:block !important; }
        .v18-dark-row { margin-top:.28rem !important; margin-bottom:.28rem !important; }
        .ptw-control-panel, [data-testid="stExpander"] details { margin-bottom:.82rem !important; }
        </style>
        """,
        unsafe_allow_html=True,
    )


def inject_metric_card_styles() -> None:
    st.markdown(
        """
    <style>
    [data-testid="stMetric"] {
        min-height: 58px !important;
        padding: 8px 10px !important;
        border-radius: 12px !important;
        box-shadow: none !important;
    }
    [data-testid="stMetricLabel"] {
        font-size: 0.70rem !important;
        line-height: 1.05 !important;
        margin-bottom: 1px !important;
    }
    [data-testid="stMetricValue"] {
        font-size: 1.12rem !important;
        line-height: 1.05 !important;
    }
    .info-mini-card {
        min-height: 84px !important;
        padding: 10px 12px !important;
        border-radius: 12px !important;
    }
    .info-mini-title { font-size: 0.86rem !important; margin-bottom: 5px !important; }
    .info-mini-main { font-size: 1.02rem !important; margin: 3px 0 !important; }
    .info-mini-sub { font-size: 0.78rem !important; line-height: 1.25 !important; }
    .info-mini-small { font-size: 0.68rem !important; }
    .rsi-box { padding: 10px 12px !important; border-radius: 12px !important; margin: 8px 0 10px 0 !important; }
    .rsi-title { font-size: 0.92rem !important; }
    .rsi-value { font-size: 1.20rem !important; }
    .v157-toolbar .stButton > button {
        min-height: 28px !important;
        padding: 0.18rem 0.42rem !important;
        font-size: 0.72rem !important;
        border-radius: 8px !important;
    }
    .v157-toolbar .stButton > button p { font-size: 0.72rem !important; line-height: 1.02 !important; }
    .v153-control-note, .v153-control-note * {
        writing-mode: horizontal-tb !important;
        text-orientation: mixed !important;
        white-space: normal !important;
        word-break: normal !important;
        overflow-wrap: normal !important;
    }
    .v153-control-note {
        max-width: 980px !important;
        min-width: min(520px, 100%) !important;
        display: block !important;
    }
    @media (max-width: 900px) {
        [data-testid="stMetric"] { min-height: 54px !important; padding: 6px 8px !important; }
        [data-testid="stMetricValue"] { font-size: 0.95rem !important; }
        .v153-control-note { min-width: 0 !important; width: 100% !important; }
    }
    </style>
    """,
        unsafe_allow_html=True,
    )
