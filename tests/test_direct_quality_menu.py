import navigation_state
from ui_library.shell import render_shell
from tests.test_mobile_native_navigation import Fake

def test_direct_quality_menu_link_is_rendered_in_market():
    st = Fake("aa_area_nav_quality")
    assert render_shell(st, "quality_valuation") == "quality"
    assert st.query_params["aa_nav"] == "quality_valuation"

def test_direct_quality_route_preselects_quality_view(monkeypatch):
    monkeypatch.setattr(navigation_state, "persist_ui_state", lambda *_args, **_kwargs: None)
    st = Fake("")
    assert navigation_state.apply_nav_target(st, "quality_valuation")
    assert st.session_state["market_room_view_v1863cb"] == "Kvalitet og prising"
    assert st.query_params["aa_nav"] == "quality_valuation"
