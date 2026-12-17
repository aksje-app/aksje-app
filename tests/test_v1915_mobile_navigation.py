from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")
VERSION = (ROOT / "app_version.py").read_text(encoding="utf-8")


# Historisk kontrakt arkivert i tests/HISTORICAL_TEST_MANIFEST.json


def test_responsive_sidebar_replaces_main_document_mobile_drawer():
    config = (ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8")
    styles = (ROOT / "ui" / "global_styles.py").read_text(encoding="utf-8")
    assert "Do not inject a second mobile/navigation DOM into the main page" in APP
    assert '[data-testid="stSidebarNav"] { display:none !important; }' in styles
    assert "showSidebarNavigation = false" in config
    assert 'section[data-testid="stSidebar"]' in styles


def test_sidebar_navigation_contains_required_main_areas():
    sidebar = (ROOT / "ui_sidebar_stable.py").read_text(encoding="utf-8")
    required = ["Oversikt", "Autonomi", "Rapport", "Jobber", "Godkjenninger", "Portefølje", "Paper Trading", "Top Picks", "Analyse", "Varsler", "Valuta", "Innstillinger"]
    combined = APP + sidebar
    for label in required:
        assert label in combined


def test_mobile_routes_cover_jobs_approvals_alerts_and_system():
    from ui_library.shell import AREA_ROUTES
    routes = (ROOT / "navigation_state.py").read_text(encoding="utf-8")
    assert {"job_schedule", "approvals", "alerts", "system"} <= {
        route.target for route in AREA_ROUTES["operations"]
    }
    assert 'if nav in {"jobber", "jobs", "scheduler", "planlegger", "tidsplan"}' in routes
    assert 'nav = "approvals"' in routes
    assert 'nav = "operations"' in routes
    assert 'nav = "system"' in routes


def test_admin_and_drift_no_long_mobile_wrapping_labels():
    from ui_library.shell import AREA_ROUTES, MAIN_ROUTES
    assert any(item.target == "drift_center" for item in MAIN_ROUTES)
    assert any(item.target == "system" for item in AREA_ROUTES["operations"])
