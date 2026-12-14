from datetime import datetime, timedelta, timezone
import re

from pages.overview import build_overview_page, recent_scheduler_health, _next_report_time
from ui_library import work_progress


def test_start_requires_a_fresh_confirmed_scheduler_result(monkeypatch):
    now = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)
    state = {
        "state": "COMPLETED",
        "completed_at": (now - timedelta(minutes=10)).isoformat(),
        "scheduler": {"state": "IDLE"},
        "scheduler_health": {"state": "OK"},
    }
    monkeypatch.setattr("scheduled_runner.load_unattended_state", lambda: state)
    assert recent_scheduler_health(now) is True
    state["scheduler"]["state"] = "DEGRADED"
    assert recent_scheduler_health(now) is False
    state["scheduler"]["state"] = "IDLE"
    state["completed_at"] = (now - timedelta(hours=2)).isoformat()
    assert recent_scheduler_health(now) is None
    model = build_overview_page([{"report_label": "Siste rapport"}], pending_approvals=None)
    assert model["hero"]["title"] == "Noe trenger oppmerksomhet"
    assert [metric["value"] for metric in model["metrics"]] == ["Ukjent", "Ubekreftet"]


def test_unavailable_report_archive_is_not_an_empty_success():
    model = build_overview_page(None, scheduler_ok=True)
    assert any(item["code"] == "REPORT_ARCHIVE_UNKNOWN" for item in model["attention_items"])
    assert model["hero"]["title"] == "Noe trenger oppmerksomhet"


def test_next_report_includes_the_afternoon_slot():
    assert _next_report_time(datetime(2026, 12, 14, 12, tzinfo=timezone.utc)) == "14:00"


def test_stale_scanner_moves_to_history_and_status_is_read_once(monkeypatch):
    old = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()

    class Storage:
        def __init__(self):
            self.keys = []

        def read_json(self, key, default):
            self.keys.append(key)
            if key == "paper_trading/scanner_status.json":
                return {
                    "state": "RUNNING", "current_ticker": "JPM", "started_at": old, "heartbeat_at": old,
                    "tickers_processed": 2, "tickers_total": 20,
                }
            return default

    class View:
        def __init__(self):
            self.opened = []
            self.captions = []

        def expander(self, label, *, expanded):
            self.opened.append((label, expanded))
            return self

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def caption(self, value):
            self.captions.append(value)

        def progress(self, percent, *, text):
            assert percent == 10
            assert "JPM" in text

    storage, view = Storage(), View()
    monkeypatch.setattr("services.storage_service.get_storage_service", lambda: storage)
    work_progress.render_live_work(view)
    assert view.opened == [("Arbeid og historikk", False)]
    assert "Ingen fersk status. Viser siste registrerte steg." in view.captions
    assert "Pågående arbeid" not in view.captions
    assert storage.keys.count("work_progress/recent.json") == 1


def test_alert_read_error_cannot_display_green_or_zero_alerts(monkeypatch):
    import sticky_topbar

    def unavailable(*args, **kwargs):
        raise OSError("Varselkilden svarte ikke")

    output = []
    monkeypatch.setattr(sticky_topbar, "collect_common_alerts", unavailable)
    monkeypatch.setattr(sticky_topbar, "_regime_label", lambda: "Regime")
    monkeypatch.setattr(sticky_topbar, "_macro_label", lambda: "Makro")
    monkeypatch.setattr(sticky_topbar, "_learning_label", lambda: "Læring")
    monkeypatch.setattr(sticky_topbar, "_market_status_chips_html", lambda: "")
    monkeypatch.setattr(sticky_topbar.st, "markdown", lambda text, **kwargs: output.append(text))
    sticky_topbar.render_sticky_topbar()
    assert "🟡 Varselstatus ukjent" in output[0]
    assert not re.search(r"\b0 varsler\b", output[0])
