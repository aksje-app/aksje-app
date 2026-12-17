from datetime import datetime, timedelta, timezone

import pytest

import app_version
import runtime_identity


@pytest.mark.parametrize(("scan_service", "scan_minutes", "scheduler_commit", "mismatch"), [
    ("aksje-app-report-scheduler", 45, "new", False),
    ("aksje-app-paper-scanner", 45, "new", True),
    ("aksje-app-report-scheduler", 5, "new", True),
    ("aksje-app-report-scheduler", 15, "new", True),
    ("aksje-app-report-scheduler", 45, "other", True),
    ("aksje-app-report-scheduler", 45, "ukjent", True),
])
def test_new_scheduler_heartbeat_supersedes_only_its_own_older_scan(
    monkeypatch, scan_service, scan_minutes, scheduler_commit, mismatch,
):
    now = datetime.now(timezone.utc)
    payload = {
        "web": {"service": "aksje-app", "version": app_version.APP_VERSION, "commit": "new",
                "observed_at": now.isoformat()},
        "report_scheduler": {"service": "aksje-app-report-scheduler", "version": app_version.APP_VERSION,
                             "commit": scheduler_commit, "observed_at": (now - timedelta(minutes=15)).isoformat()},
        "paper_scanner": {"service": scan_service, "version": "old", "commit": "old",
                          "observed_at": (now - timedelta(minutes=scan_minutes)).isoformat()},
    }
    monkeypatch.setattr(runtime_identity, "read_json", lambda *args: payload)

    snapshot = runtime_identity.runtime_identity_snapshot(max_age_minutes=90)

    assert snapshot["commit_mismatch"] is mismatch
    assert snapshot["identities"]["paper_scanner"] == payload["paper_scanner"]
    assert "paper_scanner" in snapshot["fresh_identities"]
    if not mismatch:
        assert not snapshot["version_mismatch"]
        assert "paper_scanner" in snapshot["superseded_identities"]
