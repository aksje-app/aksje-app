from pathlib import Path

from ui_library.shell import render_shell
from tests.test_mobile_native_navigation import Fake

ROOT = Path(__file__).resolve().parents[1]

def test_direct_quality_menu_link_is_rendered_in_market():
    st = Fake("aa_area_nav_quality")
    assert render_shell(st, "quality_valuation") == "quality"
    assert st.query_params["aa_nav"] == "quality_valuation"

def test_direct_quality_route_preselects_quality_view():
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    assert 'nav in {"market", "quality_valuation"}' in source
    assert 'if nav == "quality_valuation":' in source
    assert 'st.session_state["market_room_view_v1863cb"] = "Kvalitet og prising"' in source
