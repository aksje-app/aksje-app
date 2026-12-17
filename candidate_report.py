"""CSV, JSON, and print-ready HTML exports for AI Kandidattest."""
from __future__ import annotations

from datetime import datetime
import html
import json

import pandas as pd

from banner_tools import normalize_user_ticker

try:
    import yfinance as yf
except Exception:
    yf = None

from candidate_evaluation import (
    _ai_candidate_market_climate_level_v1866,
    _ai_candidate_search_label_v1864t,
    _ai_candidate_search_weight_label_v1864t,
    _ai_candidate_source_list_v1864q,
    _ai_candidate_source_support_mode_v1864u,
)


def _ai_candidate_market_climate_style_v1866() -> str:
    return """
    .climate-badge{display:inline-block;border-radius:999px;padding:4px 10px;color:#fff;font-weight:700}
    .climate-box{border:1px solid #cbd5e1;background:#f8fafc;padding:12px;border-radius:8px;margin:14px 0}
    .climate-note{color:#475569;font-size:12px;margin:4px 0 10px}
    """


def _ai_candidate_evidence_html_v1864w(row: dict) -> str:
    raw = str(row.get("Prioritert bevis") or row.get("Bevisgrunnlag") or "").strip()
    if not raw or raw == "-":
        return ""
    items = [part.strip() for part in raw.split(" || ") if part.strip()]
    if not items:
        return ""
    lis = "".join(f"<li>{html.escape(item)}</li>" for item in items)
    return f"<div class=\"evidence-list\"><h3>Hvorfor ble aksjen valgt?</h3><ol>{lis}</ol></div>"


def _ai_candidate_basename_v1864l(result: dict) -> str:
    stamp = str(result.get("created_at") or datetime.now().isoformat(timespec="seconds")).replace(":", "").replace("-", "")
    return f"ai_kandidattest_{stamp[:15]}"


def _ai_candidate_csv_v1864l(result: dict) -> bytes:
    return pd.DataFrame(result.get("rows") or []).to_csv(index=False).encode("utf-8-sig")


def _ai_candidate_json_v1864l(result: dict) -> bytes:
    return json.dumps(result, ensure_ascii=False, indent=2, default=str).encode("utf-8")


def _ai_candidate_detail_rows_v1864t(rows: list[dict], result: dict | None = None) -> list[dict]:
    result = result or {}
    evaluation = result.get("evaluation_config") if isinstance(result.get("evaluation_config"), dict) else {}
    out: list[dict] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        out.append({
            "Ticker": row.get("Ticker") or row.get("ticker"),
            "Navn": row.get("Navn") or row.get("name"),
            "Land": row.get("Land") or row.get("country"),
            "Marked": row.get("Marked") or row.get("market"),
            "Bors": row.get("Bors") or row.get("exchange"),
            "Sektor": row.get("Sektor") or row.get("sector"),
            "Tidshorisont": evaluation.get("horizon") or row.get("Tidshorisont") or "1-6 mnd",
            "Signalmodus": row.get("Signalmodus") or _ai_candidate_search_label_v1864t(evaluation),
            "Søkevekter": row.get("Søkevekter") or _ai_candidate_search_weight_label_v1864t(evaluation),
            "Klimanivå": row.get("Klimanivå"),
            "Klimaeffekt": row.get("Klimaeffekt"),
            "Klimatolkning": row.get("Klimatolkning"),
            "Markedsklima": row.get("Markedsklima"),
            "Utvalgsgrunnlag": row.get("Utvalgsgrunnlag"),
            "Bevisstatus": row.get("Bevisstatus"),
            "Prioritert bevis": row.get("Prioritert bevis"),
            "Score": row.get("Score"),
            "Confidence": row.get("Confidence"),
            "Risiko": row.get("Risiko"),
            "Anbefaling": row.get("Anbefaling"),
            "Kilder": row.get("Kilder"),
            "Kildealder": row.get("Kildealder"),
            "Kildestyrke": row.get("Kildestyrke"),
            "Kildestøtte": row.get("Kildestøtte"),
            "Klimamodus": row.get("Klimamodus"),
            "Klimajustering": row.get("Klimajustering"),
            "Klimabevis": row.get("Klimabevis"),
            "Ferske signalkilder": row.get("Ferske signalkilder"),
            "Signalstatus": row.get("Signalstatus"),
            "Estimatgrunnlag": row.get("Estimatgrunnlag"),
            "Insidergrunnlag": row.get("Insidergrunnlag"),
            "Resultatkalender": row.get("Resultatkalender"),
            "Momentumscore": row.get("Momentumscore"),
            "Estimatløftscore": row.get("Estimatløftscore"),
            "Eiertrykkscore": row.get("Eiertrykkscore"),
            "Relativ styrke": row.get("Relativ styrke"),
            "Estimatendringer": row.get("Estimatendringer"),
            "Insiderkjop": row.get("Insiderkjop"),
            "Vekst": row.get("Vekst"),
            "Teknisk trend": row.get("Teknisk trend"),
            "Volumbrudd": row.get("Volumbrudd"),
            "Resultatsjokk": row.get("Resultatsjokk"),
            "Teknisk bevis": row.get("Teknisk bevis"),
            "Siste kurs": row.get("Siste kurs"),
            "52u høy": row.get("52u høy"),
            "% av 52u": row.get("% av 52u"),
            "MA50": row.get("MA50"),
            "MA200": row.get("MA200"),
            "Over MA50": row.get("Over MA50"),
            "Over MA200": row.get("Over MA200"),
            "Volum siste": row.get("Volum siste"),
            "Volum 20d": row.get("Volum 20d"),
            "Volum 50d": row.get("Volum 50d"),
            "Volum/20d": row.get("Volum/20d"),
            "Volum/50d": row.get("Volum/50d"),
            "Likviditet": row.get("Likviditet"),
            "Slår marked": row.get("Slår marked"),
            "Slår sektor": row.get("Slår sektor"),
            "Sterke signaler": row.get("Sterke signaler"),
            "Sperrer/varsler": row.get("Sperrer/varsler"),
            "Datamangler": row.get("Datamangler"),
            "Forklaring": row.get("Forklaring"),
            "Neste handling": row.get("Neste handling"),
        })
    return out


def _ai_candidate_svg_number_v1864v(value, decimals: int = 2) -> str:
    try:
        number = float(value)
    except Exception:
        return "-"
    return f"{number:,.{decimals}f}"


def _ai_candidate_svg_compact_number_v1864v(value) -> str:
    try:
        number = float(value)
    except Exception:
        return "-"
    sign = "-" if number < 0 else ""
    number = abs(number)
    if number >= 1_000_000:
        return f"{sign}{number / 1_000_000:.1f}M"
    if number >= 1_000:
        return f"{sign}{number / 1_000:.0f}k"
    return f"{sign}{number:.0f}"


def _ai_candidate_svg_date_label_v1864v(value) -> str:
    try:
        if hasattr(value, "strftime"):
            return value.strftime("%Y-%m-%d")
    except Exception:
        pass
    return str(value or "")[:10]


def _ai_candidate_svg_series_v1864v(series, limit: int = 252) -> list[tuple[int, float]]:
    values: list[tuple[int, float]] = []
    try:
        raw = list(series.tail(limit))
    except Exception:
        raw = list(series or [])[-limit:]
    for idx, value in enumerate(raw):
        try:
            number = float(value)
        except Exception:
            continue
        if pd.notna(number):
            values.append((idx, number))
    return values


def _ai_candidate_svg_polyline_v1864v(points: list[tuple[int, float]], n: int, y_min: float, y_max: float, *, x0=54, y0=36, w=650, h=210) -> str:
    if not points or n <= 1 or y_max <= y_min:
        return ""
    coords = []
    for idx, value in points:
        x = x0 + (idx / max(1, n - 1)) * w
        y = y0 + ((y_max - value) / (y_max - y_min)) * h
        coords.append(f"{x:.1f},{y:.1f}")
    return " ".join(coords)


def _ai_candidate_svg_metric_table_v1864v(row: dict) -> str:
    keys = [
        "Utvalgsgrunnlag",
        "Bevisstatus",
        "Ferske signalkilder",
        "Signalstatus",
        "Estimatgrunnlag",
        "Insidergrunnlag",
        "Resultatkalender",
        "Siste kurs",
        "52u høy",
        "% av 52u",
        "MA50",
        "MA200",
        "Over MA50",
        "Over MA200",
        "Volum siste",
        "Volum 20d",
        "Volum 50d",
        "Volum/20d",
        "Volum/50d",
        "Likviditet",
        "Teknisk bevis",
        "Prioritert bevis",
    ]
    cells = []
    for key in keys:
        value = row.get(key)
        if value in (None, ""):
            continue
        cells.append(
            "<tr>"
            f"<th>{html.escape(str(key))}</th>"
            f"<td>{html.escape(str(value))}</td>"
            "</tr>"
        )
    return "<table class=\"metric-table\">" + "".join(cells) + "</table>" if cells else ""


def _ai_candidate_price_svg_v1864v(ticker: str, hist: pd.DataFrame) -> str:
    close = hist["Close"].dropna().tail(252)
    if close.empty:
        return "<p class=\"chart-note\">Kursgraf mangler sluttkurs.</p>"
    ma50 = close.rolling(50).mean()
    ma200 = close.rolling(200).mean()
    high_52w = float(close.max())
    last_close = float(close.iloc[-1])
    n = len(close)
    y_values: list[float] = [float(v) for v in close if pd.notna(v)] + [high_52w, last_close]
    y_values += [float(v) for v in ma50.dropna() if pd.notna(v)]
    y_values += [float(v) for v in ma200.dropna() if pd.notna(v)]
    y_min = min(y_values)
    y_max = max(y_values)
    padding = max((y_max - y_min) * 0.08, abs(y_max) * 0.02, 1.0)
    y_min -= padding
    y_max += padding
    x0, y0, w, h = 54, 36, 650, 210
    grid = []
    for step in range(5):
        y = y0 + (step / 4) * h
        value = y_max - (step / 4) * (y_max - y_min)
        grid.append(f"<line x1=\"{x0}\" y1=\"{y:.1f}\" x2=\"{x0 + w}\" y2=\"{y:.1f}\" class=\"grid\" />")
        grid.append(f"<text x=\"8\" y=\"{y + 4:.1f}\" class=\"axis-label\">{_ai_candidate_svg_number_v1864v(value, 1)}</text>")
    def y_for(value: float) -> float:
        return y0 + ((y_max - value) / (y_max - y_min)) * h
    high_y = y_for(high_52w)
    last_y = y_for(last_close)
    close_line = _ai_candidate_svg_polyline_v1864v(_ai_candidate_svg_series_v1864v(close, 252), n, y_min, y_max, x0=x0, y0=y0, w=w, h=h)
    ma50_line = _ai_candidate_svg_polyline_v1864v(_ai_candidate_svg_series_v1864v(ma50, 252), n, y_min, y_max, x0=x0, y0=y0, w=w, h=h)
    ma200_line = _ai_candidate_svg_polyline_v1864v(_ai_candidate_svg_series_v1864v(ma200, 252), n, y_min, y_max, x0=x0, y0=y0, w=w, h=h)
    first_label = _ai_candidate_svg_date_label_v1864v(close.index[0])
    mid_label = _ai_candidate_svg_date_label_v1864v(close.index[len(close) // 2])
    last_label = _ai_candidate_svg_date_label_v1864v(close.index[-1])
    ticker_text = html.escape(str(ticker))
    return f"""
<svg class="report-chart" viewBox="0 0 760 300" role="img" aria-label="{ticker_text} kursgraf">
  <rect x="0" y="0" width="760" height="300" class="chart-bg" />
  <text x="10" y="18" class="chart-title">{ticker_text} kurs, MA50/MA200 og 52-ukers høyde</text>
  <g class="legend">
    <line x1="10" y1="285" x2="36" y2="285" class="price-line" /><text x="42" y="289">Kurs</text>
    <line x1="96" y1="285" x2="122" y2="285" class="ma50-line" /><text x="128" y="289">MA50</text>
    <line x1="184" y1="285" x2="210" y2="285" class="ma200-line" /><text x="216" y="289">MA200</text>
    <line x1="278" y1="285" x2="304" y2="285" class="high-line" /><text x="310" y="289">52u høy {_ai_candidate_svg_number_v1864v(high_52w)}</text>
    <line x1="438" y1="285" x2="464" y2="285" class="last-line" /><text x="470" y="289">Siste {_ai_candidate_svg_number_v1864v(last_close)}</text>
  </g>
  {"".join(grid)}
  <line x1="{x0}" y1="{high_y:.1f}" x2="{x0 + w}" y2="{high_y:.1f}" class="high-line" />
  <line x1="{x0}" y1="{last_y:.1f}" x2="{x0 + w}" y2="{last_y:.1f}" class="last-line" />
  <polyline points="{close_line}" class="price-line" fill="none" />
  <polyline points="{ma50_line}" class="ma50-line" fill="none" />
  <polyline points="{ma200_line}" class="ma200-line" fill="none" />
  <text x="{x0}" y="270" class="axis-label">{html.escape(first_label)}</text>
  <text x="{x0 + (w / 2) - 34:.1f}" y="270" class="axis-label">{html.escape(mid_label)}</text>
  <text x="{x0 + w - 70:.1f}" y="270" class="axis-label">{html.escape(last_label)}</text>
</svg>"""


def _ai_candidate_volume_svg_v1864v(ticker: str, hist: pd.DataFrame) -> str:
    if "Volume" not in hist:
        return "<p class=\"chart-note\">Volumgraf mangler volumdata.</p>"
    volume = hist["Volume"].dropna().tail(252)
    if volume.empty:
        return "<p class=\"chart-note\">Volumgraf mangler volumdata.</p>"
    vol20 = volume.rolling(20).mean()
    vol50 = volume.rolling(50).mean()
    n = len(volume)
    y_values = [float(v) for v in volume if pd.notna(v)]
    y_values += [float(v) for v in vol20.dropna() if pd.notna(v)]
    y_values += [float(v) for v in vol50.dropna() if pd.notna(v)]
    y_min = 0.0
    y_max = max(y_values) if y_values else 1.0
    if y_max <= 0:
        y_max = 1.0
    y_max *= 1.12
    x0, y0, w, h = 54, 32, 650, 150
    bars = []
    bar_w = max(1.0, (w / max(1, n)) * 0.70)
    for idx, value in enumerate([float(v) if pd.notna(v) else 0.0 for v in volume]):
        x = x0 + (idx / max(1, n - 1)) * w
        bar_h = (value / y_max) * h
        y = y0 + h - bar_h
        bars.append(f"<rect x=\"{x:.1f}\" y=\"{y:.1f}\" width=\"{bar_w:.1f}\" height=\"{bar_h:.1f}\" class=\"volume-bar\" />")
    grid = []
    for step in range(4):
        y = y0 + (step / 3) * h
        value = y_max - (step / 3) * y_max
        grid.append(f"<line x1=\"{x0}\" y1=\"{y:.1f}\" x2=\"{x0 + w}\" y2=\"{y:.1f}\" class=\"grid\" />")
        grid.append(f"<text x=\"8\" y=\"{y + 4:.1f}\" class=\"axis-label\">{_ai_candidate_svg_compact_number_v1864v(value)}</text>")
    vol20_line = _ai_candidate_svg_polyline_v1864v(_ai_candidate_svg_series_v1864v(vol20, 252), n, y_min, y_max, x0=x0, y0=y0, w=w, h=h)
    vol50_line = _ai_candidate_svg_polyline_v1864v(_ai_candidate_svg_series_v1864v(vol50, 252), n, y_min, y_max, x0=x0, y0=y0, w=w, h=h)
    ticker_text = html.escape(str(ticker))
    return f"""
<svg class="report-chart" viewBox="0 0 760 230" role="img" aria-label="{ticker_text} volumgraf">
  <rect x="0" y="0" width="760" height="230" class="chart-bg" />
  <text x="10" y="18" class="chart-title">{ticker_text} volum mot 20/50-dagers snitt</text>
  <g class="legend">
    <rect x="10" y="210" width="12" height="8" class="volume-bar" /><text x="28" y="218">Volum</text>
    <line x1="92" y1="214" x2="118" y2="214" class="vol20-line" /><text x="124" y="218">Volum 20d</text>
    <line x1="228" y1="214" x2="254" y2="214" class="vol50-line" /><text x="260" y="218">Volum 50d</text>
  </g>
  {"".join(grid)}
  {"".join(bars)}
  <polyline points="{vol20_line}" class="vol20-line" fill="none" />
  <polyline points="{vol50_line}" class="vol50-line" fill="none" />
</svg>"""


def _ai_candidate_detail_chart_blocks_html_v1864v(rows: list[dict], *, max_charts: int = 12) -> str:
    blocks: list[str] = []
    for idx, row in enumerate(rows or []):
        if idx >= max_charts:
            remaining = len(rows or []) - max_charts
            if remaining > 0:
                blocks.append(f"<p class=\"chart-note\">{remaining} ekstra valgte kandidater er med i tabellen, men grafene er begrenset for å holde rapporten håndterbar.</p>")
            break
        ticker = normalize_user_ticker(row.get("Ticker") or row.get("ticker"))
        if not ticker:
            continue
        name = html.escape(str(row.get("Navn") or row.get("name") or ticker))
        meta = " | ".join(
            html.escape(str(value))
            for value in [row.get("Land"), row.get("Marked"), row.get("Bors"), row.get("Sektor")]
            if value not in (None, "")
        )
        hist, err = _ai_candidate_chart_history_v1864u(ticker)
        if hist is None or hist.empty:
            chart_html = f"<p class=\"chart-note\">Kurs- og volumgraf kunne ikke hentes for {html.escape(ticker)}: {html.escape(str(err or 'ukjent feil'))}</p>"
        else:
            chart_html = _ai_candidate_price_svg_v1864v(ticker, hist) + _ai_candidate_volume_svg_v1864v(ticker, hist)
        blocks.append(
            "<section class=\"chart-block\">"
            f"<h2>{html.escape(ticker)} - {name}</h2>"
            f"<p class=\"chart-meta\">{meta}</p>"
            f"{_ai_candidate_evidence_html_v1864w(row)}"
            f"{_ai_candidate_svg_metric_table_v1864v(row)}"
            f"{chart_html}"
            "</section>"
        )
    return "".join(blocks)


def _ai_candidate_market_climate_html_v1865(result: dict | None = None) -> str:
    climate = (result or {}).get("market_climate") if isinstance(result, dict) else {}
    if not isinstance(climate, dict) or not climate:
        return "<p><b>Markedsklima:</b> Ikke lagret i denne rapporten.</p>"
    evaluation = (result or {}).get("evaluation_config") if isinstance(result, dict) else {}
    evaluation = evaluation if isinstance(evaluation, dict) else {}
    level = climate.get("climate_level") if isinstance(climate.get("climate_level"), dict) else {}
    if not level:
        level = _ai_candidate_market_climate_level_v1866(score=climate.get("climate_score"))
    color = html.escape(str(level.get("Farge") or "#64748b"))
    code = html.escape(str(level.get("Fargekode") or "-"))
    level_text = html.escape(str(level.get("Nivå") or climate.get("label") or "-"))
    range_text = html.escape(str(level.get("Scoreintervall") or "-"))
    interpretation = html.escape(str(level.get("Tolkning") or "-"))
    factor_rows = climate.get("factor_rows") if isinstance(climate.get("factor_rows"), list) else []
    factor_cols = ["Faktor", "Score", "Status", "Målt verdi", "Lavt nivå", "Normalt nivå", "Høyt nivå", "Nivå", "Bevis"]
    factor_table = pd.DataFrame(factor_rows).reindex(columns=factor_cols).to_html(index=False, escape=True) if factor_rows else ""
    level_rows = climate.get("level_rows") if isinstance(climate.get("level_rows"), list) else []
    level_cols = ["Faktor", "Målt verdi", "Lavt nivå", "Normalt nivå", "Høyt nivå", "Nivå", "Score", "Tolkning"]
    level_table = pd.DataFrame(level_rows).reindex(columns=level_cols).to_html(index=False, escape=True) if level_rows else ""
    ranges = climate.get("score_ranges") if isinstance(climate.get("score_ranges"), list) else []
    range_table = pd.DataFrame(ranges).reindex(columns=["Nivå", "Score", "Tolkning"]).to_html(index=False, escape=True) if ranges else ""
    missing = ", ".join(str(x) for x in (climate.get("missing_factors") or [])) or "-"
    mode = html.escape(str(climate.get("mode") or "-"))
    weight = html.escape(str(evaluation.get("market_climate_score_weight", "-")))
    cap_threshold = html.escape(str(evaluation.get("market_climate_cap_threshold", "-")))
    low_score_cap = html.escape(str(evaluation.get("market_climate_low_score_cap", "-")))
    cap_enabled = "Ja" if evaluation.get("market_climate_cap_enabled", False) else "Nei"
    return (
        f"<style>{_ai_candidate_market_climate_style_v1866()}</style>"
        "<div class='method'>"
        "<h2>Markedsklima ved kjøring</h2>"
        f"<p><span class='climate-badge' style='background:{color}'>{code}: {level_text}</span> "
        f"<b>Scoreintervall:</b> {range_text} | <b>Modus:</b> {mode}</p>"
        f"<p>{interpretation}</p>"
        f"<p><b>Status:</b> {html.escape(str(climate.get('summary') or '-'))}</p>"
        f"<p><b>Handling:</b> {html.escape(str(climate.get('action') or '-'))}</p>"
        f"<p><b>Scoreeffekt:</b> maks klimaeffekt {weight}, cap aktiv {cap_enabled}, svakt klima under {cap_threshold}, maks kandidat-score ved svakt klima {low_score_cap}.</p>"
        "<p class='climate-note'>Når modus er Bruk i score, trekker rød/oransje klima kandidatene ned og kan cappe score. Grønt klima kan gi litt mer rom til vekst og momentum, men erstatter ikke aksjesignalene.</p>"
        f"{range_table}"
        f"{level_table}"
        f"<p><b>Manglende klimafaktorer:</b> {html.escape(missing)}</p>"
        f"{factor_table}"
        "</div>"
    )


def _ai_candidate_detail_html_v1864t(rows: list[dict], result: dict | None = None) -> bytes:
    result = result or {}
    detail_rows = _ai_candidate_detail_rows_v1864t(rows, result)
    table = pd.DataFrame(detail_rows).to_html(index=False, escape=True) if detail_rows else "<p>Ingen valgte kandidater.</p>"
    chart_blocks = _ai_candidate_detail_chart_blocks_html_v1864v(detail_rows)
    title = "AI Kandidattest - detaljrapport"
    created = html.escape(str(result.get("created_at") or datetime.now().isoformat(timespec="seconds")))
    source = html.escape(str(result.get("source") or ""))
    market = html.escape(str(result.get("market") or ""))
    evaluation = result.get("evaluation_config") if isinstance(result.get("evaluation_config"), dict) else {}
    climate_html = _ai_candidate_market_climate_html_v1865(result)
    body = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>{title}</title>
<style>
body {{ font-family: Arial, sans-serif; margin: 24px; color: #111827; }}
button {{ padding: 8px 12px; margin-bottom: 16px; }}
table {{ border-collapse: collapse; width: 100%; font-size: 12px; }}
th, td {{ border: 1px solid #d1d5db; padding: 6px 8px; text-align: left; vertical-align: top; }}
th {{ background: #e5f3ff; }}
.method {{ background:#f8fafc; border:1px solid #d1d5db; padding:12px; margin:16px 0; }}
.chart-block {{ border:1px solid #d1d5db; padding:12px; margin:18px 0; page-break-inside: avoid; }}
.chart-block h2 {{ margin:0 0 4px 0; font-size:18px; }}
.chart-meta, .chart-note {{ color:#475569; font-size:12px; margin:4px 0 10px 0; }}
.evidence-list {{ background:#f8fafc; border:1px solid #d1d5db; padding:10px 12px; margin:10px 0 12px 0; max-width:980px; }}
.evidence-list h3 {{ margin:0 0 6px 0; font-size:14px; }}
.evidence-list ol {{ margin:0; padding-left:20px; }}
.evidence-list li {{ margin:4px 0; }}
.metric-table {{ margin:8px 0 12px 0; max-width:920px; }}
.metric-table th {{ width:160px; background:#f1f5f9; }}
.report-chart {{ width:100%; max-width:980px; display:block; margin:10px 0; background:#fff; }}
.chart-bg {{ fill:#ffffff; stroke:#cbd5e1; stroke-width:1; }}
.grid {{ stroke:#e2e8f0; stroke-width:1; }}
.axis-label {{ fill:#64748b; font-size:10px; font-family:Arial, sans-serif; }}
.chart-title {{ fill:#0f172a; font-size:13px; font-weight:700; font-family:Arial, sans-serif; }}
.legend text {{ fill:#334155; font-size:11px; font-family:Arial, sans-serif; }}
.price-line {{ stroke:#006fd6; stroke-width:2.2; }}
.ma50-line {{ stroke:#64b5ff; stroke-width:1.6; }}
.ma200-line {{ stroke:#ef4444; stroke-width:1.6; }}
.high-line {{ stroke:#111827; stroke-width:1.4; stroke-dasharray:5 4; }}
.last-line {{ stroke:#10b981; stroke-width:1.4; stroke-dasharray:6 4; }}
.volume-bar {{ fill:#1478d4; opacity:.72; }}
.vol20-line {{ stroke:#64b5ff; stroke-width:1.5; }}
.vol50-line {{ stroke:#ef4444; stroke-width:1.5; }}
@media print {{ button {{ display:none; }} body {{ margin: 14mm; }} tr {{ page-break-inside: avoid; }} }}
</style></head>
<body><button onclick="window.print()">Skriv ut / lagre som PDF</button>
<h1>{title}</h1>
<p><b>Opprettet:</b> {created} | <b>Kilde:</b> {source} | <b>Marked:</b> {market}</p>
<div class="method">
<p><b>Signalmodus:</b> {html.escape(_ai_candidate_search_label_v1864t(evaluation))}</p>
<p><b>Søkevekter:</b> {html.escape(_ai_candidate_search_weight_label_v1864t(evaluation))}</p>
<p><b>Kildestøtte:</b> {html.escape(_ai_candidate_source_support_mode_v1864u(evaluation))}</p>
<p>Detaljrapporten viser konkret hvilke delsignaler, kildefunn, sperrer, datamangler og anbefalinger hver valgt aksje bygger på.</p>
</div>
{climate_html}
{chart_blocks}
{table}
</body></html>"""
    return body.encode("utf-8")


def _ai_candidate_html_v1864l(result: dict) -> bytes:
    rows = result.get("rows") or []
    table = pd.DataFrame(rows).to_html(index=False, escape=True) if rows else "<p>Ingen kandidater.</p>"
    title = "AI Kandidattest"
    created = html.escape(str(result.get("created_at") or ""))
    source = html.escape(str(result.get("source") or ""))
    market = html.escape(str(result.get("market") or ""))
    sources = ", ".join(_ai_candidate_source_list_v1864q(result.get("sources") or result.get("source")))
    evaluation = result.get("evaluation_config") if isinstance(result.get("evaluation_config"), dict) else {}
    profile = html.escape(str(evaluation.get("profile_name") or "Standard"))
    method_rows = [
        {"Parameter": key, "Verdi": value}
        for key, value in evaluation.items()
        if key != "profile_name"
    ]
    live_summary = result.get("live_signal_enrichment") if isinstance(result.get("live_signal_enrichment"), dict) else {}
    if live_summary:
        method_rows.extend([
            {"Parameter": f"ferske_ai_signaler_{key}", "Verdi": value}
            for key, value in live_summary.items()
        ])
    method_table = pd.DataFrame(method_rows).to_html(index=False, escape=True) if method_rows else "<p>Standardoppsett.</p>"
    climate_html = _ai_candidate_market_climate_html_v1865(result)
    body = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>{title}</title>
<style>
body {{ font-family: Arial, sans-serif; margin: 24px; color: #111827; }}
button {{ padding: 8px 12px; margin-bottom: 16px; }}
table {{ border-collapse: collapse; width: 100%; font-size: 12px; }}
th, td {{ border: 1px solid #d1d5db; padding: 6px 8px; text-align: left; vertical-align: top; }}
th {{ background: #e5f3ff; }}
.method {{ background:#f8fafc; border:1px solid #d1d5db; padding:12px; margin:16px 0; }}
@media print {{ button {{ display:none; }} body {{ margin: 14mm; }} tr {{ page-break-inside: avoid; }} }}
</style></head>
<body><button onclick="window.print()">Skriv ut / lagre som PDF</button>
<h1>{title}</h1>
<p><b>Opprettet:</b> {created} | <b>Kilde:</b> {source} | <b>Marked:</b> {market}</p>
<div class="method">
<h2>Metode og evaluering</h2>
<p><b>Valgte kilder:</b> {html.escape(sources)} | <b>Profil:</b> {profile}</p>
<p><b>Signalmodus:</b> {html.escape(_ai_candidate_search_label_v1864t(evaluation))} | <b>Søkevekter:</b> {html.escape(_ai_candidate_search_weight_label_v1864t(evaluation))}</p>
<p><b>Kildestøtte:</b> {html.escape(_ai_candidate_source_support_mode_v1864u(evaluation))}</p>
<p>Marked gir grunnscore. Importerte kilder kan brukes som ren info eller som støtte i score, avhengig av valgt kildestøtte. Når kildestøtte står på info eller ingen, løfter ikke gamle institusjonelle data rangeringen. Tersklene styrer anbefaling og varsel.</p>
<p>Hard signalmodus betyr at bare valgte signalfamilier teller i søkescore. Spesialsøk bruker ferdige signalvekter som vises i rapporten. Manglende datakilder vises som datamangler, og sperrer/varsler dokumenteres per rad.</p>
{method_table}
</div>
{climate_html}
{table}
</body></html>"""
    return body.encode("utf-8")


def _ai_candidate_chart_history_v1864u(ticker: str):
    if yf is None:
        return None, "yfinance er ikke tilgjengelig"
    symbol = normalize_user_ticker(ticker)
    if not symbol:
        return None, "Ticker mangler"
    try:
        hist = yf.Ticker(symbol).history(period="1y", auto_adjust=False)
    except Exception as exc:
        return None, str(exc)[:160]
    if hist is None or not isinstance(hist, pd.DataFrame) or hist.empty or "Close" not in hist:
        return None, "Ingen historikk fra datakilden"
    return hist.dropna(subset=["Close"]), ""
