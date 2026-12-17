import json

from streamlit.testing.v1 import AppTest

import candidate_evaluation
import pages.ai_candidate
import services.storage_service
from candidate_report import _ai_candidate_csv_v1864l, _ai_candidate_html_v1864l, _ai_candidate_json_v1864l


def test_candidate_workspace_runs_and_exports_saved_results(tmp_path, monkeypatch):
    store = services.storage_service.StorageService(tmp_path, mode="local", database_url="")
    monkeypatch.setattr(services.storage_service, "get_storage_service", lambda: store)
    monkeypatch.setattr(candidate_evaluation, "load_settings", lambda: {})
    monkeypatch.setattr(candidate_evaluation, "load_latest_market_climate_snapshot", lambda: {})
    monkeypatch.setattr(candidate_evaluation, "_ai_candidate_finnhub_ready_v1864x", lambda: False)
    monkeypatch.setattr(candidate_evaluation, "_ai_candidate_fmp_ready_v1864y", lambda: False)
    monkeypatch.setattr(candidate_evaluation, "_ai_candidate_overlay_maps_v1864l", dict)
    monkeypatch.setattr(pages.ai_candidate, "_ai_candidate_source_status_v1864l", lambda _config: [])
    monkeypatch.setattr(candidate_evaluation, "resolve_universe_tickers", lambda *_args, **_kwargs: [])

    app = AppTest.from_string("""
from pages.ai_candidate import render_ai_candidate_test

def rank_market(label, tickers, **options):
    return [{"ticker": ticker, "name": "Test candidate", "score": 6.5} for ticker in tickers]

render_ai_candidate_test(
    render_sources=lambda rows: None,
    rank_market=rank_market,
    decide_candidate=lambda row: {"action_now": "Vent"},
    pipeline_service=lambda: None,
    open_stage=lambda stage: None,
)
""", default_timeout=15).run()
    assert not app.exception
    app.text_input(key="ai_candidate_single_ticker_v1864t").set_value("eqnr.ol").run()
    app.button(key="ai_candidate_run_v1864l").click().run()
    assert not app.exception
    assert any(message.value == "AI Kandidattest ferdig: 1 kandidater." for message in app.success)

    result = store.read_json("analysis_snapshots/ai_candidate_test_latest.json")
    assert result["input_tickers"] == ["EQNR.OL"]
    assert result["rows"][0]["Ticker"] == "EQNR.OL"
    assert "EQNR.OL" in _ai_candidate_csv_v1864l(result).decode("utf-8-sig")
    assert b"EQNR.OL" in _ai_candidate_html_v1864l(result)
    assert json.loads(_ai_candidate_json_v1864l(result)) == result
