from datetime import datetime, timedelta, timezone

import pytest
import market_intelligence as mi


def fixed_run():
    old = (datetime.now(timezone.utc) - timedelta(minutes=180)).isoformat()
    return {
        "run_id": "RUN-LATE", "created_at": old, "scheduled_for": old,
        "trigger": "SCHEDULED", "persistence": {"ok": True},
        "pdf_delivery": {"generated": True, "validated": True, "published": True},
        "notification": {"sent": False, "terminal": True, "terminal_reason": "EXPIRED_REPORT"},
    }


@pytest.mark.parametrize("job_id", [spec["job_id"] for spec in mi.REQUIRED_REPORT_SPECS])
def test_fixed_report_bypasses_expiry_but_respects_disabled_channel(monkeypatch, job_id):
    job = mi.JobProfile(job_id=job_id, name="Fixed", notify_pushover=False, notification_mode="ALWAYS")
    run = fixed_run()
    monkeypatch.setattr(mi, "_read", lambda *a, **k: {})
    monkeypatch.setattr(mi, "_write", lambda *a, **k: None)
    assert mi._required_scheduled_delivery(job, run)
    assert mi._notification(job, run) == (False, "Pushover er deaktivert for jobben")


@pytest.mark.parametrize("override", [
    {"trigger": "MANUAL"}, {"test_run": True}, {"suppress_notifications": True},
    {"report_test_series": {"series_id": "TEST"}}, {"scheduled_for": ""},
    {"persistence": {"ok": False}}, {"pdf_delivery": {"generated": True}},
])
def test_nonproduction_or_invalid_report_keeps_expiry(override):
    job = mi.JobProfile(job_id="MI-REQUIRED-EVENING", name="Fixed")
    assert not mi._required_scheduled_delivery(job, {**fixed_run(), **override})


def test_recover_expired_fixed_report_once(monkeypatch):
    jobs, _ = mi.ensure_required_report_jobs([])
    job = next(j for j in jobs if j.job_id == "MI-REQUIRED-EVENING")
    run = fixed_run()
    monkeypatch.setattr(mi, "load_jobs", lambda: jobs)
    monkeypatch.setattr(mi, "load_job_history", lambda limit=500: [
        {"job_id": job.job_id, "run_id": run["run_id"], "type": "Planlagt", "pushover_sent": False}
    ])
    monkeypatch.setattr(mi, "load_run", lambda _: run)
    calls = []
    def send(job, value):
        calls.append(value["run_id"])
        return True, "Sendt"
    monkeypatch.setattr(mi, "_notification", send)
    monkeypatch.setattr(mi, "_write", lambda *a, **k: None)
    monkeypatch.setattr(mi, "_append_job_history", lambda *a: None)
    assert mi.retry_pending_required_report_deliveries()["sent"] == 1
    assert mi.retry_pending_required_report_deliveries()["attempted"] == []
    assert calls == ["RUN-LATE"]


def test_existing_receipt_prevents_duplicate(monkeypatch):
    job = mi.JobProfile(job_id="MI-REQUIRED-EVENING", name="Fixed")
    run = fixed_run()
    monkeypatch.setattr(mi, "_read", lambda *a, **k: {"RUN-LATE": {"sent": True}})
    assert mi._notification(job, run)[0] is True
