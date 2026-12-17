"""Actual full-app browser flows with isolated offline state, not authentication tests."""
import json
from io import BytesIO
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.request import urlopen
import zipfile
import pytest

pytestmark=pytest.mark.skipif(os.getenv('SYSTEM_BROWSER_TEST')!='1',reason='Enable explicitly; requires a Chromium executable')

@pytest.fixture(scope='module')
def app_server():
    import tempfile
    runtime=tempfile.mkdtemp(prefix='aksje-browser-regression-')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    env={**os.environ,'AUDIT_UI_FIXTURE':'1','AUDIT_UI_ACTIVE':'1','APP_RUNTIME_ROOT':runtime,'STORAGE_MODE':'local',
         'DATABASE_URL':'','AUTH_DATABASE_URL':'','AUTH_STORAGE_MODE':'local',
         'RUNTIME_BACKGROUND_ENABLED':'false','REPORT_SCHEDULER_ENABLED':'false',
         'PAPER_TRADING_ENABLED':'false','ALLOW_LOCAL_STORAGE_FALLBACK':'true'}
    with open(runtime+'/server.log','w') as log:
        proc=subprocess.Popen([sys.executable,'-m','streamlit','run','scripts/system_revision_asgi_fixture.py',
            '--server.port='+str(port),'--server.headless=true','--browser.gatherUsageStats=false'],env=env,stdout=log,stderr=log)
        base='http://127.0.0.1:'+str(port)
        try:
            for _ in range(100):
                try:
                    if urlopen(base+'/_stcore/health',timeout=1).status==200:break
                except Exception:time.sleep(.2)
            else:raise AssertionError('Full app did not start')
            class AppAddress(str):
                pass
            address = AppAddress(base)
            address.runtime_root = Path(runtime)
            yield address
        finally:
            proc.terminate();proc.wait(timeout=10)

@pytest.mark.parametrize('width',[1280,375])
def test_paper_zip_download_read_only_and_return(app_server,width):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ.get('BROWSER_EXECUTABLE') or None)
        page=browser.new_page(viewport={'width':width,'height':900},accept_downloads=True)
        page.goto(app_server+'/?aa_nav=paper_trading')
        page.get_by_role('heading',name='💼 Handel – Paper Trading',exact=True).wait_for()
        panel=page.locator('[data-testid="stExpander"]').filter(has_text='📦 Paper Trading – diagnose og historikk (ZIP)')
        panel.locator('summary').click()
        page.get_by_role('button',name='Lag diagnose-ZIP',exact=True).click()
        with page.expect_download() as download:
            page.get_by_role('button',name='Last ned Paper Trading diagnose-ZIP',exact=True).click()
        with zipfile.ZipFile(BytesIO(Path(download.value.path()).read_bytes())) as z:
            assert z.testzip() is None
            files={name:json.loads(z.read(name)) for name in z.namelist()}
        assert files['manifest.json']['read_only'] is True
        assert files['manifest.json']['economic_verification']['status']=='IKKE VERIFISERT'
        assert files['paper_trades.json']==[]
        assert files['paper_portfolio.json']['positions']=={}
        assert not page.locator('[data-testid="stException"]').count()
        menu_started=time.monotonic()
        if width<768:
            page.locator('.st-key-aa_mobile_nav_overview button').click()
        else:
            page.locator('.st-key-sidebar_nav_v19022_dashboard button').click()
        page.get_by_role('heading').filter(has_text='God').first.wait_for()
        assert 'aa_nav=dashboard' in page.url
        menu_seconds=time.monotonic()-menu_started
        print(f'SINGLE_MENU_CLICK width={width} seconds={menu_seconds:.3f}')
        assert menu_seconds<10
        browser.close()

@pytest.mark.parametrize('width',[1280,375])
def test_report_menu_opens_reports_from_simple_mode(app_server,width):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ.get('BROWSER_EXECUTABLE') or None)
        page=browser.new_page(viewport={'width':width,'height':900})
        page.goto(app_server+'/?aa_nav=reports')
        page.get_by_role('heading').filter(has_text='Rapportsenter').first.wait_for(timeout=45000)
        assert not page.locator('[data-testid="stException"]').count()
        # The workspace selector is inside a collapsed expander. Verify the
        # destination and its restoration, rather than a hidden radio's role.
        assert 'aa_tab=reports' in page.url
        page.reload()
        page.get_by_role('heading').filter(has_text='Rapportsenter').first.wait_for(timeout=45000)
        assert not page.locator('[data-testid="stException"]').count()
        browser.close()

@pytest.mark.parametrize('width',[1280,375])
@pytest.mark.parametrize('slug,label',[
    ('overview','Oversikt'),('reports','Rapporter'),('orchestrator','Orkestrering og tidsplan'),
    ('autonomous_portfolio','Autonom portefølje'),('learning_portfolio','Læringsportefølje'),
    ('architecture','Ekspertkontroll'),('operations','Varsler og drift'),
    ('strategy_versions','Strategiversjoner'),('strategy_lab','Strategy Lab'),('engine_details','Motorresultater')])
def test_autonomy_workspace_rendering(app_server,width,slug,label):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ.get('BROWSER_EXECUTABLE') or None)
        page=browser.new_page(viewport={'width':width,'height':900})
        page.goto(app_server+'/?aa_nav=autonomy&aa_tab='+slug)
        if slug == "overview":
            page.get_by_role('heading', name='🧠 Autonomi', exact=True).wait_for(timeout=30000)
            page.get_by_text('Ekspertmodus', exact=True).click()
        page.get_by_text('Aktiv arbeidsflate: '+label+'.',exact=False).first.wait_for(timeout=20000)
        page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'",timeout=30000)
        assert not page.locator('[data-testid="stException"]').count()
        if slug == 'learning_portfolio':
            page.get_by_role('heading', name='Learning 2.0', exact=True).wait_for()
            page.get_by_role('button', name='Bestill manuell evaluering').wait_for()
            panel = page.locator('[data-testid="stExpander"]').filter(has=page.locator('summary').filter(has_text='Parameterdetaljer'))
            panel.locator('summary').click()
            page.get_by_text('Produksjonsverdi 73.0', exact=False).wait_for()
            assert panel.bounding_box()['width'] <= width
        browser.close()


@pytest.mark.parametrize('width', [1280, 375])
@pytest.mark.parametrize('route', [
    'dashboard', 'analysis', 'top_picks', 'long_engine', 'ai', 'fx_alerts',
    'market', 'super_portfolio', 'superfund', 'system', 'quality_valuation',
    'quality_reports', 'drift_center', 'jobs', 'approvals', 'operations',
])
def test_active_routes_and_control_inventory(app_server, width, route, tmp_path):
    """Open active routes and every rendered tab; inventory is not an action pass."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get('BROWSER_EXECUTABLE') or None)
        page = browser.new_page(viewport={'width': width, 'height': 900}, accept_downloads=True)
        from streamlit.proto.ForwardMsg_pb2 import ForwardMsg
        finished = []
        def observe_socket(ws):
            def receive(frame):
                if not isinstance(frame, bytes):
                    return
                message = ForwardMsg()
                message.ParseFromString(frame)
                if message.WhichOneof('type') == 'script_finished' and message.script_finished == ForwardMsg.FINISHED_SUCCESSFULLY:
                    finished.append(True)
            ws.on('framereceived', receive)
        page.on('websocket', observe_socket)
        import uuid
        probe = uuid.uuid4().hex
        page.goto(app_server + '/?aa_nav=' + route + '&audit_probe=' + probe)
        receipt = app_server.runtime_root / ('render-complete-' + probe + '.json')
        deadline = time.monotonic() + 30
        while not receipt.exists() and time.monotonic() < deadline:
            assert not page.locator('[data-testid="stException"]').count(), page.locator('[data-testid="stException"]').all_text_contents()
            page.wait_for_timeout(100)
        assert receipt.exists(), 'App script did not complete: ' + route
        deadline = time.monotonic() + 30
        while not finished and time.monotonic() < deadline:
            page.wait_for_timeout(100)
        assert finished, 'Browser did not receive the completed rendering: ' + route
        # React applies websocket deltas asynchronously. The navigation shell
        # must have real text before taking the control inventory.
        if width < 768:
            page.locator('.st-key-aa_mobile_nav_overview button').wait_for(state='attached', timeout=30000)
        else:
            page.get_by_role('button', name='Logg ut', exact=True).wait_for(state='attached', timeout=30000)
        page.wait_for_timeout(300)
        page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'", timeout=45000)
        assert not page.locator('[data-testid="stException"]').count(), page.locator('[data-testid="stException"]').all_text_contents()
        assert page.get_by_role('heading').count(), 'Expected actual page content'
        # Tabs use real Streamlit callbacks/reruns, including panels hidden at first render.
        tabs = page.get_by_role('tab').all_text_contents()
        for label in dict.fromkeys(tabs):
            tab = page.get_by_role('tab', name=label, exact=True).first
            if tab.is_visible():
                tab.click()
                page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'", timeout=45000)
                assert not page.locator('[data-testid="stException"]').count(), label
        controls = page.evaluate('''() => [...document.querySelectorAll('button,input,select,a,[role="combobox"],[role="slider"]')].map(e => ({tag:e.tagName,role:e.getAttribute('role'),label:e.innerText||e.getAttribute('aria-label')||e.getAttribute('placeholder')||e.name,disabled:!!e.disabled,visible:!!e.getClientRects().length}))''')
        destination = Path(os.environ.get('AUDIT_CONTROL_OUTPUT', str(tmp_path)))
        destination.mkdir(parents=True, exist_ok=True)
        (destination / f'{route}-{width}.json').write_text(json.dumps({'route':route,'width':width,'url':page.url,'headings':page.get_by_role('heading').all_text_contents(),'tabs_executed':tabs,'controls_observed':controls},ensure_ascii=False,indent=2))
        page.screenshot(path=str(destination / f'{route}-{width}.png'), full_page=True)
        browser.close()


@pytest.mark.parametrize('width', [1280, 375])
def test_currency_settings_save_and_reload(app_server, width):
    from playwright.sync_api import sync_playwright, expect
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ.get('BROWSER_EXECUTABLE') or None)
        page=browser.new_page(viewport={'width':width,'height':900})
        page.goto(app_server+'/?aa_nav=fx_alerts')
        page.get_by_role('heading',name='Varseloppsett',exact=True).wait_for(timeout=30000)
        page.get_by_label('Nedre grense',exact=True).fill('1.8123')
        page.get_by_label('Øvre grense',exact=True).fill('2.0123')
        for label in ('Aktiv', 'Send Pushover ved brudd'):
            if page.get_by_role('checkbox',name=label,exact=True).is_checked():
                page.get_by_text(label,exact=True).click()
        page.get_by_role('button',name='Lagre varsel',exact=True).click()
        page.get_by_text('Valutavarselet er lagret.',exact=False).wait_for(timeout=30000)
        page.reload()
        expect(page.get_by_label('Nedre grense',exact=True)).to_have_value('1.8123',timeout=30000)
        expect(page.get_by_label('Øvre grense',exact=True)).to_have_value('2.0123')
        assert not page.get_by_role('checkbox',name='Aktiv',exact=True).is_checked()
        assert not page.get_by_role('checkbox',name='Send Pushover ved brudd',exact=True).is_checked()
        assert not page.locator('[data-testid="stException"]').count()
        browser.close()


@pytest.mark.parametrize('width', [1280, 375])
def test_system_settings_and_full_stop_preserve_execution_block(app_server, width):
    from playwright.sync_api import sync_playwright, expect
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ.get('BROWSER_EXECUTABLE') or None)
        page=browser.new_page(viewport={'width':width,'height':900})
        page.goto(app_server+'/?aa_nav=system')
        page.get_by_label('Søkintervall minutter',exact=True).wait_for(timeout=30000)
        if page.get_by_role('checkbox',name='Bakgrunnssøk aktiv',exact=True).is_checked():
            page.get_by_text('Bakgrunnssøk aktiv',exact=True).click()
        page.get_by_label('Søkintervall minutter',exact=True).fill('19')
        page.get_by_role('button',name='💾 Lagre søk/cron som ventende',exact=True).click()
        page.get_by_text('Søk/cron lagret som ventende',exact=False).wait_for(timeout=30000)
        page.reload()
        expect(page.get_by_label('Søkintervall minutter',exact=True)).to_have_value('19',timeout=30000)
        assert not page.get_by_role('checkbox',name='Bakgrunnssøk aktiv',exact=True).is_checked()
        page.get_by_role('button',name='⛔ Full stopp / ferie',exact=True).click()
        page.get_by_role('button',name='🔓 Slå av Full stopp',exact=True).wait_for(timeout=30000)
        expect(page.get_by_role('button',name='⚡ Kjør auto-kjøp nå',exact=True)).to_be_disabled()
        page.reload()
        page.get_by_role('button',name='🔓 Slå av Full stopp',exact=True).click(timeout=30000)
        page.get_by_role('button',name='⛔ Full stopp / ferie',exact=True).wait_for(timeout=30000)
        assert not page.locator('[data-testid="stException"]').count()
        browser.close()


@pytest.mark.parametrize('width',[1280,375])
@pytest.mark.parametrize('route,family',[
    ('paper_trading','paper'),('super_portfolio','super_portfolio'),
    ('autonomy&aa_tab=autonomous_portfolio','autonomy')])
def test_nok_accounting_status_and_complete_draft_downloads(app_server,width,route,family,tmp_path,monkeypatch):
    """Real UI downloads: no account auto-creation; documented draft stays inactive."""
    from playwright.sync_api import sync_playwright
    from services.storage_service import StorageService
    from services import portfolio_accounting as accounting
    from test_portfolio_accounting import opening
    # Use the same isolated runtime as this browser server. Never touch the
    # ordinary runtime or a production connection. No activation call is made.
    storage=StorageService(app_server.runtime_root/'data'/'services',database_url='',mode='local')
    assert str(storage.base_dir).startswith('/tmp/aksje-browser-')
    existing=storage.read_json(accounting.key(family))
    if not existing:
        accounting.prepare(family,opening(True),prepared_by='TEST ONLY browser draft',storage=storage)
    before=storage.read_json(accounting.key(family))
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ.get('BROWSER_EXECUTABLE') or None)
        page=browser.new_page(viewport={'width':width,'height':900},accept_downloads=True)
        page.goto(app_server+'/?aa_nav='+route)
        panel = _open_accounting_panel(page, 'NOK-regnskap – dokumentert periode og historikk')
        panel.get_by_text('Status: Utkast – ikke aktivert',exact=True).wait_for()
        assert 'Historiske modellresultater, inkludert tap, beholdes' in panel.inner_text()
        page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'",timeout=45000)
        with page.expect_download() as download:
            panel.get_by_role('button',name='Last ned NOK-regnskap og journal (JSON)',exact=True).press('Enter')
        data=json.loads(Path(download.value.path()).read_bytes())
        assert data['status']=='DRAFT'
        assert data['new_period']['approval'] is None
        assert data['new_period']['carried_opening_unrealized_nok']==-2000
        assert data['new_period']['period_net_pnl_nok']==0
        assert data['new_period']['verification']['status']=='BESTÅTT'
        assert data['legacy_result_basis']=='HISTORISK – IKKE VERIFISERT NETTO NOK'
        with page.expect_download() as download:
            panel.get_by_role('button',name='Last ned full NOK-journal (CSV)',exact=True).press('Enter')
        import csv
        text=Path(download.value.path()).read_text(encoding='utf-8-sig')
        rows=list(csv.reader(__import__('io').StringIO(text)))
        assert len(rows)==2 and rows[1][1]=='PREPARED'
        assert not page.locator('[data-testid="stException"]').count()
        browser.close()
    assert storage.read_json(accounting.key(family))==before


@pytest.mark.parametrize('width',[1280,375])
def test_native_fund_accounting_download_preserves_model(app_server,width):
    """Legacy accounting is preserved internally, not surfaced as active P&L."""
    from services.superfund_accounting import audit_native
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ.get('BROWSER_EXECUTABLE') or None)
        page=browser.new_page(viewport={'width':width,'height':900})
        page.goto(app_server+'/?aa_nav=superfund')
        page.get_by_role('heading',name='Superfondportefølje',exact=True).wait_for()
        page.get_by_role('heading',name='Superporteføljen – ny periode').wait_for()
        assert page.get_by_text('NOK-regnskap – Superfonds eksisterende modell').count()==0
        assert page.get_by_text('Modellportefølje NOK',exact=True).count()==0
        assert page.locator('[data-testid="stException"]').count()==0
        browser.close()
    # The legacy model can still be audited by internal code without presenting
    # any old gains/losses or allowing it to become a new operating balance.
    legacy=audit_native({'initial_capital':1000000,'cash':1000000,'positions':{}}, at='2026-10-29T12:00:00+00:00')
    assert legacy['separate_operational_ledger'] is False


@pytest.mark.parametrize('width',[1280,375])
def test_documented_model_dividend_and_cashflow_report(app_server,width,monkeypatch):
    """UI integration with synthetic isolated model evidence, not production."""
    # Model setup must opt into test scope; an unset environment safely defaults
    # to production and must continue to reject unsigned activation there.
    monkeypatch.setenv('APP_ENVIRONMENT','test')
    from playwright.sync_api import sync_playwright
    from services.storage_service import StorageService
    from services import portfolio_accounting as accounting
    from test_economic_events import event,mark
    from test_portfolio_accounting import AT,quote,opening
    storage=StorageService(app_server.runtime_root/'data'/'services',database_url='',mode='local')
    assert str(storage.base_dir).startswith('/tmp/aksje-browser-')
    assert not storage.using_postgres()
    doc=storage.read_json(accounting.key('paper'))
    if not doc:
        doc=accounting.prepare('paper',opening(True),prepared_by='TEST ONLY isolated browser',storage=storage)
    if doc['status']=='DRAFT':
        accounting.approve('paper',dict(approved_by='TEST ONLY browser reviewer',approval_ref='TEST ONLY model test',
            family='paper',opening_sha256=doc['opening_sha256'],start_at=doc['account']['created_at'],approved_at=AT,scope='test'),storage=storage)
    accounting.record_event('paper',event('DIVIDEND','BROWSER-DIV',ticker='TEST',entitlement_at=AT,
        entitlement_source_ref='TEST ONLY model entitlement',entitled_quantity=10,per_share_local=1,
        currency='USD',fx_quote=quote(),withholding_nok=15),storage=storage)
    accounting.record_event('paper',event('DEPOSIT','BROWSER-CAP',amount_nok=1000,
        valuation_marks={'TEST':mark()}),storage=storage)
    before=storage.read_json(accounting.key('paper'))
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ.get('BROWSER_EXECUTABLE') or None)
        page=browser.new_page(viewport={'width':width,'height':900},accept_downloads=True)
        page.goto(app_server+'/?aa_nav=paper_trading')
        panel = _open_accounting_panel(page, 'NOK-regnskap – dokumentert periode og historikk')
        panel.get_by_text('Tidsvektet avkastning med dokumentert NAV ved kapitalbevegelser.',exact=True).wait_for()
        page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'",timeout=45000)
        with page.expect_download() as download:
            panel.get_by_role('button',name='Last ned NOK-regnskap og journal (JSON)',exact=True).press('Enter')
        result=json.loads(Path(download.value.path()).read_bytes())['new_period']
        assert result['dividend_income_nok']==85
        assert result['external_net_flows_nok']==1000
        assert result['period_net_pnl_nok']==85
        assert result['verification']['status']=='BESTÅTT'
        assert not page.locator('[data-testid="stException"]').count()
        browser.close()
    assert storage.read_json(accounting.key('paper'))==before


def _open_accounting_panel(page, title):
    """Open the expander after routing finishes replacing the workspace."""
    panel = page.locator('[data-testid="stExpander"]').filter(has_text=title)
    summary = panel.locator('summary').first
    summary.wait_for(timeout=45000)
    page.wait_for_function(
        "document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'",
        timeout=45000,
    )
    # Mobile layout can shift between pointer-down and click. Keyboard
    # activation opens the native disclosure without depending on its position.
    summary.press('Enter')
    return panel


@pytest.mark.parametrize('width',[1280,375])
@pytest.mark.parametrize('route,family,capital',[
    ('paper_trading','paper',100000),('autonomy&aa_tab=autonomous_portfolio','autonomy',500000),
    ('super_portfolio','super_portfolio',1000000)])
def test_controlled_restart_plan_preserves_history_and_never_activates(app_server,width,route,family,capital):
    """Read-only new-start planning at desktop/mobile, without production input."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ.get('BROWSER_EXECUTABLE') or None)
        page=browser.new_page(viewport={'width':width,'height':900},accept_downloads=True)
        page.goto(app_server+'/?aa_nav='+route)
        panel = _open_accounting_panel(page, 'Kontrollert ny start – separat simuleringsperiode')
        panel.get_by_text('Tidligere strategilæring: beholdes med modeller, parametere og observasjoner.',exact=True).wait_for()
        page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'",timeout=45000)
        with page.expect_download() as download:
            panel.get_by_role('button',name='Last ned restartplan / valgt ny periode (JSON)',exact=True).press('Enter')
        data=json.loads(Path(download.value.path()).read_bytes())
        assert data['status']=='WAITING_FOR_VERIFIED_ARCHIVE'
        assert data['capital_nok']==capital and data['positions']=={}
        assert data['learning_reset'] is False and data['legacy_sales_created'] is False
        assert data['activation_enabled'] is False and data['start_at'] is None
        assert page.get_by_role('button',name='Reset til startkapital',exact=True).count()==0
        assert page.get_by_role('button',name='Nullstill autonom konto',exact=True).count()==0
        assert not page.locator('[data-testid="stException"]').count()
        browser.close()


@pytest.mark.parametrize('width',[1280,375])
@pytest.mark.parametrize('route,family',[
    ('paper_trading','paper'),('autonomy&aa_tab=autonomous_portfolio','autonomy'),('super_portfolio','super_portfolio')])
def test_documented_restart_metrics_charts_and_all_downloads(app_server,width,route,family,sealed,monkeypatch):
    from datetime import datetime,timedelta,timezone
    from services.storage_service import StorageService
    from services import simulation_restart as restart,portfolio_accounting as ledger,restart_trading as trading
    from test_restart_trading import evidence
    import pandas as pd
    from pypdf import PdfReader
    from playwright.sync_api import sync_playwright
    monkeypatch.setenv('APP_ENVIRONMENT','test')
    storage=StorageService(app_server.runtime_root/'data'/'services',database_url='',mode='local')
    root,receipt,cert,key=sealed
    period_id='browser-'+family+'-'+str(width)
    start=(datetime.now(timezone.utc)+timedelta(seconds=1)).isoformat()
    bundle=restart.prepare(period_id,start_at=start,prepared_by='TEST ONLY browser reviewer',archive_root=root,
        archive_id=receipt['archive_id'],certificate=cert,private_key=key,storage=storage)
    scoped=restart.AccountStorage(period_id,storage)
    for name,doc in bundle['accounts'].items():
        ledger.approve(name,dict(approved_by='TEST ONLY',approval_ref='TEST browser capital',family=name,
            opening_sha256=doc['opening_sha256'],start_at=start,approved_at=start,scope='test'),storage=scoped)
    def decision(session):
        session.fill('TEST','BUY',10,100,'TEST ONLY existing ordinary decision');return {'ok':True}
    trading.run(period_id=period_id,family=family,run_id='browser-fill',at=start,evidence=evidence(start),settings={},
                operation=decision,strategy_input={},account_ref=trading.account_reference(period_id,family,storage=storage),storage=storage)
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ.get('BROWSER_EXECUTABLE') or None)
        page=browser.new_page(viewport={'width':width,'height':900},accept_downloads=True)
        page.goto(app_server+'/?aa_nav='+route)
        panel = _open_accounting_panel(page, 'Kontrollert ny start – separat simuleringsperiode')
        panel.get_by_label('Periode-ID for innsyn i klargjort ny konto').fill(period_id)
        panel.get_by_label('Periode-ID for innsyn i klargjort ny konto').press('Enter')
        metric=panel.get_by_text('Nettoavkastning etter kostnader %',exact=True)
        # The old page can still be idle immediately after Enter. Wait for the
        # requested report before inspecting the expander that rerender replaces.
        metric.wait_for(state='attached',timeout=30000)
        page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'",timeout=30000)
        if not panel.locator('details').first.evaluate('(element) => element.open'):
            panel.locator('summary').first.press('Enter')
        metric.wait_for(state='visible',timeout=30000)
        page.wait_for_function("document.querySelector('[data-testid=stApp]')?.getAttribute('data-test-script-state') === 'notRunning'",timeout=30000)
        assert not page.locator('[data-testid="stException"]').count()
        assert panel.get_by_text('Realisert resultat NOK',exact=True).is_visible()
        assert panel.get_by_text('Urealisert resultat NOK',exact=True).is_visible()
        panel.get_by_role('button',name='Last ned valgt NOK-periode (CSV)',exact=True).scroll_into_view_if_needed()
        panel.locator('[data-testid="stVegaLiteChart"]').wait_for(state='attached',timeout=15000)
        for fmt in ['csv','xlsx','pdf','zip']:
            with page.expect_download() as download:
                panel.get_by_role('button',name='Last ned valgt NOK-periode ('+fmt.upper()+')',exact=True).press('Enter')
            raw=Path(download.value.path()).read_bytes()
            if fmt=='pdf': assert period_id in ''.join(p.extract_text() for p in PdfReader(BytesIO(raw)).pages)
            elif fmt=='csv': assert period_id in raw.decode('utf-8-sig')
            elif fmt=='xlsx':
                book=pd.read_excel(BytesIO(raw),sheet_name=None)
                assert len(book['Beholdning'])==1 and len(book['Handler'])==1
                assert book['Oversikt'].iloc[0]['periode']==period_id
            else:
                with zipfile.ZipFile(BytesIO(raw)) as z:
                    assert z.testzip() is None
                    data=json.loads(z.read('nok_periode.json'))
                    assert data['family']==family and data['period_id']==period_id
                    assert data['account']['new_period']['cash_nok']==restart.CAPITALS[family]-10010
        assert panel.get_by_text('Tidligere strategilæring: beholdes med modeller, parametere og observasjoner.',exact=True).is_visible()
        browser.close()


# Synthetic archive fixtures stay outside the app runtime and Git.
from test_simulation_restart import certificate,sources,dump_program,sealed


@pytest.mark.parametrize('width',[390,1280])
def test_public_pdf_download_is_a_real_file_when_static_preview_fails(app_server,width,tmp_path):
    """The phone attachment path must survive a missing transient preview URL."""
    import base64,hashlib,secrets
    from datetime import datetime,timedelta,timezone
    from reportlab.pdfgen import canvas
    from services.storage_service import StorageService
    from playwright.sync_api import sync_playwright
    output=BytesIO();pdf=canvas.Canvas(output);pdf.drawString(60,740,'Synthetic PDF for file attachment');pdf.showPage();pdf.save()
    expected=output.getvalue();token=secrets.token_urlsafe(32)
    preview_path=Path(__file__).resolve().parents[1]/'static'/'reports'/('public_report_'+token+'.pdf')
    storage=StorageService(app_server.runtime_root/'data'/'services',mode='local',database_url='')
    assert not storage.using_postgres()
    storage.write_json('public_reports/'+token+'.json',{
        'token':token,'report_id':'PDF-FILE-EXPORT-TEST','filename':'rapport_for_deling.pdf',
        'expires_at':(datetime.now(timezone.utc)+timedelta(days=1)).isoformat(),
        'pdf_base64':base64.b64encode(expected).decode('ascii')})
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ.get('BROWSER_EXECUTABLE') or None,args=['--no-sandbox'])
        try:
            page=browser.new_page(viewport={'width':width,'height':900},accept_downloads=True)
            page.route('**/app/static/reports/**',lambda route:route.abort())
            page.goto(app_server+'/?public_report_token='+token+'&report_view=page')
            page.get_by_role('heading',name='Rapport',exact=True).wait_for(timeout=30000)
            before_url=page.url
            with page.expect_download(timeout=10000) as pending:
                page.get_by_role('button',name='Last ned PDF-fil',exact=True).click(timeout=3000)
            download=pending.value
            assert download.suggested_filename=='rapport_for_deling.pdf'
            target=tmp_path/download.suggested_filename;download.save_as(target)
            assert hashlib.sha256(target.read_bytes()).digest()==hashlib.sha256(expected).digest()
            from pypdf import PdfReader
            assert 'Synthetic PDF for file attachment' in PdfReader(target).pages[0].extract_text()
            assert page.url==before_url
            assert page.get_by_role('heading',name='Rapport',exact=True).is_visible()
            assert not page.locator('[data-testid="stException"]').count()
        finally:
            browser.close()
            preview_path.unlink(missing_ok=True)
