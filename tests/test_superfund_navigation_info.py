"""Execute actual router functions, fresh sessions and user-visible evidence."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import navigation_state
from navigation_state import *
from quality_stability_contract import is_supported_deep_link_nav
from superfund_presentation import decision_context, candidate_views, candidate_card, resolve_identity, investment_focus


def router(st):
    def run(fn, *args):
        with patch.object(navigation_state, "persist_ui_state"), patch.object(
            navigation_state, "load_ui_state", return_value={"nav": "dashboard"},
        ):
            return fn(st, *args)

    return {
        "_apply_nav_target_v18658": lambda nav: run(navigation_state.apply_nav_target, nav),
        "_apply_mobile_nav_query_v18646": lambda: run(navigation_state.restore_navigation),
    }


def test_superfund_refresh_restores_actual_router_before_start_fallback():
    st=SimpleNamespace(session_state={},query_params={'aa_nav':'superfund','aa_group':'Fond','aa_panel':'Superfond','aa_tab':'Kandidater'})
    router(st)['_apply_mobile_nav_query_v18646']()
    assert st.session_state['active_nav_target_v18674c']=='superfund'
    assert st.session_state['sf_section']=='Kandidater'
    assert st.query_params['aa_nav']=='superfund'
    # Another non-action run must leave route intact.
    router(st)['_apply_mobile_nav_query_v18646']()
    assert st.session_state['active_nav_target_v18674c']=='superfund'


def test_native_click_lease_wins_over_stale_start_url_and_panel():
    from tests.test_mobile_native_navigation import Fake
    from ui_library.shell import render_shell
    st=Fake('aa_area_nav_superfund')
    st.session_state={'persistent_nav_bootstrap_done_v18661':True,'active_nav_target_v18674c':'dashboard',
                      'ai_control_center_active_panel_v1863aj':'Old panel'}
    st.query_params={'aa_nav':'dashboard','aa_panel':'Old panel','aa_tab':'reports','mobile_nav':'dashboard','panel':'Old panel'}
    render_shell(st,'overview')
    route=st.session_state[GLOBAL_NAVIGATION_ROUTE_LEASE_KEY_V19220_RC14]
    consume_global_navigation_route_v19220_rc14(st)
    ns=router(st);ns['_apply_nav_target_v18658'](route['nav'])
    ns['_apply_mobile_nav_query_v18646']()
    assert st.session_state['active_nav_target_v18674c']=='superfund'
    assert st.query_params['aa_panel']=='Superfond'
    assert st.reruns==1
    assert st.query_params.get('aa_tab')!='reports'
    assert 'mobile_nav' not in st.query_params and 'panel' not in st.query_params


def test_all_visible_shell_links_are_supported_on_new_session():
    from ui_library.shell import AREA_ROUTES, MAIN_ROUTES

    for item in MAIN_ROUTES:
        assert is_supported_deep_link_nav(item.target), item.slug
    for routes in AREA_ROUTES.values():
        for item in routes:
            assert is_supported_deep_link_nav(item.target), item.slug


def test_selected_report_surface_restores_from_user_navigation_file(tmp_path, monkeypatch):
    monkeypatch.setattr(navigation_state, "runtime_data_path", lambda *parts: tmp_path.joinpath(*parts))
    signed_in = {"auth_user": {"username": "report-user"}}
    old_session = SimpleNamespace(session_state=dict(signed_in), query_params={
        "aa_nav": "autonomy", "aa_tab": "reports", "aa_subtab": "report_archive",
    })
    navigation_state.restore_navigation(old_session)
    saved = navigation_state.load_ui_state(old_session)
    assert saved["version"] == navigation_state.APP_VERSION
    assert saved["nav"] == "autonomy"
    assert saved["tab"] == "reports"
    assert saved["subtab"] == "report_archive"

    new_session = SimpleNamespace(session_state=dict(signed_in), query_params={})
    navigation_state.restore_navigation(new_session)
    assert new_session.session_state["autonomy_core_workspace_slug_v1882"] == "reports"
    assert new_session.query_params["aa_subtab"] == "report_archive"
    assert navigation_state.load_ui_state(new_session) == saved

    another_user = SimpleNamespace(session_state={"auth_user": {"username": "another-user"}})
    assert navigation_state.load_ui_state(another_user) == {}


def test_navigation_storage_retries_and_logs_write_failure(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(navigation_state, "runtime_data_path", lambda *parts: tmp_path.joinpath(*parts))
    st = SimpleNamespace(session_state={"auth_user": {"username": "report-user"}})
    write = navigation_state.atomic_write_json

    def unavailable(_path: Path, _payload):
        raise PermissionError("test")

    monkeypatch.setattr(navigation_state, "atomic_write_json", unavailable)
    navigation_state.persist_ui_state(st, nav="analysis")
    assert "Could not save navigation state (PermissionError)" in caplog.text
    assert navigation_state.load_ui_state(st) == {}

    monkeypatch.setattr(navigation_state, "atomic_write_json", write)
    navigation_state.persist_ui_state(st, nav="analysis")
    assert navigation_state.load_ui_state(st)["nav"] == "analysis"


def test_mobile_navigation_link_preserves_client_timezone_and_drops_old_state():
    st = SimpleNamespace(query_params={
        "aa_subtab": "report_archive", "remember_token": "token", "client_tz": "Europe/Oslo",
    })
    href = navigation_state.mobile_nav_href(st, "top_picks")
    assert parse_qs(urlsplit(href).query) == {
        "client_tz": ["Europe/Oslo"], "mobile_nav": ["top_picks"],
    }


def test_orders_get_actual_returns_price_and_bounded_history_without_fabrication():
    row={'id':'A','name':'Xtrackers MSCI Brazil UCITS ETF','kind':'etf','isin':'LU123','price':901,'currency':'EUR',
         'score':20,'returns':{'yield_1w':19.43,'yield_1m':16.56,'yield_3m':29.60},'rank':1,'blocks':[],
         'observations':[{'price_at':f'2026-01-{n:02d}','nok_price':100+n} for n in range(1,70)],
         'risk':5,'cost_pct':.34}
    original=deepcopy(row);context=decision_context(row)
    assert len(context['price_history_nok'])==60 and row==original
    assert context['price']==901 and context['returns']['yield_1w']==19.43
    top=candidate_views([row])['top_candidates'][0]
    assert top['price_history_nok']==context['price_history_nok']
    # Existing snapshot's thin identity can reuse candidate evidence.
    s={'fund_identity':{'A':{'name':row['name']}},'candidates':[row]}
    assert resolve_identity(s,{'id':'A','side':'BUY'})['price']==901
    html=candidate_card(top,True)
    assert '19.43%' in html and '901.00 EUR' in html
    assert 'Registreringsland' not in html and 'Rangeringspoeng' not in html
    assert 'indeksnavn' in investment_focus(row)


def test_unknown_development_is_not_reported_as_zero():
    html=candidate_card({'name':'Unknown','returns':{},'blocks':[]})
    assert '0.00%' not in html and 'Ikke oppgitt' in html
