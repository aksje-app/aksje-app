from contextlib import nullcontext
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from learning_evidence import CONTRACT, EVIDENCE_FIELDS, evaluate, qualify
from learning_experiments import checksum
from learning_parameter_registry import PARAMETERS
from learning_weekly_runtime import ROOT, STATE, request_manual, run, scheduled_slot, worker_lock
from services.storage_service import StorageService
from test_revision_trade_postgres import pg
from test_simulation_restart import certificate, sources, dump_program, sealed, storage, prepare

NOW = datetime(2026, 12, 13, 8, tzinfo=timezone.utc)


def test_learning_screen_explains_completed_evaluation_without_pairs(monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest
    import autonomy_parameter_governance
    import public_report_store
    import services.storage_service
    import settings_store
    import ui.learning_control_center

    service = StorageService(tmp_path, mode='local', database_url='')
    week, _, _ = scheduled_slot(NOW)
    service.write_json(STATE, {
        'job': {'status': 'COMPLETED'},
        'worker_exit': 'EXITED',
        'latest': {'completed_at': NOW.isoformat(), 'input_sessions': 0, 'qualified_sessions': 0,
                   'completed_comparisons': 0, 'proposals': 0},
        'last_weekly': {'id': week},
    })
    from services.learning_measurement_audit import KEY as AUDIT, HORIZONS
    service.write_json(AUDIT, {'latest': {
        'status': 'UFULLSTENDIG', 'checked_at': NOW.isoformat(), 'commit': 'test-commit',
        'horizons': {str(day): {'due': 2, 'stored': 1, 'checked': 1, 'missing': 1} for day in HORIZONS},
        'checked_pairs_20d': 0,
    }})
    token = 'A' * 43
    service.write_json(f'{ROOT}delivery/{week}.json', {
        'public_report_token': token, 'public_pdf_name': 'learning.pdf', 'state': 'SENT',
    })
    monkeypatch.setattr(services.storage_service, 'get_storage_service', lambda: service)
    monkeypatch.setattr(settings_store, 'load_settings', lambda: {'display_timezone': 'Europe/Oslo'})
    monkeypatch.setattr(ui.learning_control_center, 'production_profile', lambda _service: ({}, 'test'))
    monkeypatch.setattr(autonomy_parameter_governance, 'render_decisions', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(autonomy_parameter_governance, 'render_history', lambda _st: None)
    monkeypatch.setattr(public_report_store, 'load_public_pdf', lambda _token: {'data': b'%PDF-1.4'})

    app = AppTest.from_string(
        'from ui.learning_control_center import render_learning_control_center\n'
        'render_learning_control_center()'
    ).run()

    assert not app.exception
    assert 'Parametertesting venter på registrerte data for parvise sammenligninger.' in [item.value for item in app.info]
    captions = [item.value for item in app.caption]
    assert not any(caption.startswith('Sist fullført') for caption in captions)
    assert any('ingen aktiv kildekampanje' in caption for caption in captions)
    assert any('Kontrollerte 20-dagerspar' in caption for caption in captions)
    assert len(app.selectbox[0].options) == len(PARAMETERS)
    share = next(panel for panel in app.expander if panel.label == 'Kopier rapportlenke')
    assert token in share.code[0].value
    assert not any('Tilbake til programmet' in block.value for block in app.markdown)


def rows(count=160):
    day = NOW - timedelta(days=230)
    result = []
    while len(result) < count:
        if day.weekday() < 5:
            n = len(result)
            refs = {field: checksum([field, n]) for field in EVIDENCE_FIELDS}
            baseline = {'return': (.001 if n % 3 else -.002), 'cost_nok': 95,
                        'capital_utilization': .7, 'trades': 2, 'closed_pnl_nok': [-10 if n % 3 == 0 else 21]}
            result.append({'contract': CONTRACT, 'strategy_id': 'strategy', 'config_sha256': 'cfg',
                           'observed_at': day.isoformat(), 'decision_at': day.isoformat(),
                           'closed_at': (day + timedelta(hours=1)).isoformat(),
                           'session': day.date().isoformat(), 'source_refs': refs,
                           'regime': ('UP', 'DOWN', 'SIDEWAYS')[n % 3], 'champion': baseline,
                           'challenger': dict(baseline, **{'return': baseline['return'] + .0015})})
        day += timedelta(days=1)
    return result


def test_qualification_separates_bad_future_incomplete_and_duplicate():
    data = rows(6)
    bad = deepcopy(data[2])
    bad['observed_at'] = (NOW + timedelta(days=3)).isoformat()
    missing = deepcopy(data[3])
    missing['source_refs'].pop('fx')
    pending = deepcopy(data[4])
    pending.update(observed_at=NOW.isoformat(), decision_at=NOW.isoformat(),
                   closed_at=(NOW + timedelta(days=1)).isoformat(),
                   session=(NOW + timedelta(days=1)).date().isoformat())
    # Use a weekday with the outcome maturing later during the same session.
    monday = NOW + timedelta(days=1)
    pending.update(observed_at=monday.isoformat(), decision_at=monday.isoformat(),
                   closed_at=(monday + timedelta(hours=1)).isoformat())
    accepted, issues = qualify([data[0], data[1], data[0], bad, missing, pending],
                                strategy_id='strategy', config_sha256='cfg', now=monday)
    assert accepted == data[:2]
    assert set(issues) == {'Duplikat: handelsdag', 'Ufullstendig: fx',
                           'Ugyldig: tidsrekkefølge eller NOK-regnskap',
                           'Foreløpig: venter på handelsdagens avslutning'}


def test_paired_results_require_holdout_sensitivity_and_later_shadow():
    paired = rows()
    freeze = datetime.fromisoformat(paired[119]['closed_at']) + timedelta(minutes=1)
    review_at = datetime.fromisoformat(paired[-1]['closed_at']) + timedelta(days=1)
    pending = evaluate(paired[:120], paired[:120], frozen_at=freeze, now=review_at)
    assert pending['status'] == 'KLAR FOR SKYGGESTEST'
    result = evaluate(paired, paired[:120], frozen_at=freeze, now=review_at)
    assert result == evaluate(paired, paired[:120], frozen_at=freeze, now=review_at)
    assert result['status'] == 'KLAR FOR BRUKERVURDERING'
    assert result['periods']['holdout']['sessions'] == 40
    assert result['shadow']['lower_bound_session_pp'] > 0
    assert evaluate(paired, [], frozen_at=freeze, now=review_at)['status'].startswith('AVVIST')
    assert evaluate(paired[:35], [], frozen_at=freeze, now=review_at)['status'] == 'MANGLER DATAGRUNNLAG'
    flat = [{**item, 'challenger': item['champion']} for item in paired]
    assert evaluate(flat, flat, frozen_at=freeze, now=review_at)['status'] == 'INGEN DOKUMENTERT FORBEDRING'


def register_test_evidence(service, monkeypatch):
    import learning_weekly_runtime as runtime
    from autonomous_portfolio import AutonomousParameters

    config = asdict(AutonomousParameters())
    monkeypatch.setattr(runtime, 'production_profile', lambda _: (config, 'strategy'))
    parameter = 'minimum_investment_score'
    fingerprint = checksum(config)
    paired = [{**row, 'config_sha256': fingerprint} for row in rows(1)]
    runtime.register_evidence_locked(service, parameter, {
        'parameter': parameter, 'contract': CONTRACT, 'strategy_id': 'strategy',
        'config_sha256': fingerprint, 'values': PARAMETERS[parameter].candidates(config[parameter]),
        'frozen_at': NOW.isoformat(), 'rows': paired, 'sensitivity': paired,
    })


def test_empty_weekly_and_manual_requests_wait_without_report(tmp_path, monkeypatch):
    import learning_weekly_runtime as runtime

    service = StorageService(tmp_path, mode='local', database_url='')
    monkeypatch.setattr(runtime, 'production_profile', lambda _: pytest.fail('Empty evaluation loads production profile'))
    previous = {'id': '2026-W49', 'input_sessions': 0}
    week, _, _ = scheduled_slot(NOW)
    state = {'latest': previous, 'manual': {'requested_at': NOW.isoformat()},
             'job': {'status': 'RUNNING', 'id': week, 'kind': 'WEEKLY', 'datasets': {}}}
    service.write_json(STATE, state)

    assert run(service, now=NOW)['status'] == 'WAITING_FOR_EVIDENCE'
    saved = service.read_json(STATE)
    assert saved['job']['status'] == 'WAITING_FOR_EVIDENCE'
    assert saved['latest'] == previous
    assert saved['manual'] == state['manual']
    assert 'last_weekly' not in saved
    assert service.read_json(f'{ROOT}runs/{week}.json') is None
    assert run(service, now=NOW + timedelta(minutes=30))['status'] == 'WAITING_FOR_EVIDENCE'
    assert service.read_json(STATE) == saved
    register_test_evidence(service, monkeypatch)
    assert run(service, now=NOW + timedelta(minutes=30))['status'] == 'COMPLETED'


def test_pending_legacy_empty_report_is_not_sent(tmp_path, monkeypatch):
    import notifier
    import public_report_store
    from learning_weekly_report import deliver

    service = StorageService(tmp_path, mode='local', database_url='')
    week, _, _ = scheduled_slot(NOW)
    key = f'{ROOT}runs/{week}.json'
    service.write_json(STATE, {'last_weekly': {'id': week, 'key': key}})
    service.write_json(key, {'completed_at': NOW.isoformat(), 'input_sessions': 0, 'datasets': {}})
    monkeypatch.setattr(notifier, 'send_pushover_alert', lambda *a, **k: pytest.fail('Empty report notification'))
    monkeypatch.setattr(public_report_store, 'publish_durable_pdf', lambda *a, **k: pytest.fail('Empty report PDF'))

    assert deliver(service, now=NOW)['status'] == 'WAITING_FOR_EVIDENCE'
    delivery_key = f'{ROOT}delivery/{week}.json'
    assert service.read_json(delivery_key) is None
    service.write_json(delivery_key, {'state': 'SENT'})
    assert deliver(service, now=NOW)['state'] == 'SENT'


def test_independent_catchup_and_manual_resume(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_RUNTIME_ROOT', str(tmp_path))
    service = StorageService(tmp_path, mode='local', database_url='')
    register_test_evidence(service, monkeypatch)
    monday = NOW + timedelta(days=1)
    assert scheduled_slot(monday)[0] == scheduled_slot(NOW)[0]
    with worker_lock(service) as first:
        with worker_lock(service) as second:
            assert first and not second
    assert run(service, now=monday, deadline=0)['status'] == 'CHECKPOINTED'
    assert run(service, now=monday)['status'] == 'COMPLETED'
    assert run(service, now=monday)['status'] == 'NOT_DUE'
    request_manual(service, 'operator')
    request_manual(service, 'second')
    assert run(service, now=monday)['id'].startswith('MANUAL-')
    state = service.read_json(STATE)
    assert state['latest']['rows']['minimum_investment_score']['before'] == 73
    assert state['latest']['rows']['minimum_investment_score']['status'] == 'MANGLER DATAGRUNNLAG'
    assert set(state['latest']['rows']) & PARAMETERS.keys() == {'minimum_investment_score'}
    assert 'manual' not in state
    assert service.read_json('autonomous_portfolio/parameters.json') is None


@pytest.mark.parametrize(('change', 'projection'), [
    (1_200_000_000, 5_142_857_142),
    (-1_200_000_000, -5_142_857_142),
])
def test_weekly_resume_preserves_growth_projection_for_large_changes(tmp_path, monkeypatch, change, projection):
    import learning_weekly_runtime as runtime

    service = StorageService(tmp_path, mode='local', database_url='')
    register_test_evidence(service, monkeypatch)
    previous_bytes = 2_800_000_000
    service.write_json(STATE, {'database': {
        'database_bytes': previous_bytes, 'measured_at': (NOW - timedelta(days=7)).isoformat(),
    }})
    monkeypatch.setattr(runtime, 'database_measure', lambda _: {'database_bytes': previous_bytes + change})

    assert run(service, now=NOW - timedelta(minutes=30), deadline=0)['status'] == 'CHECKPOINTED'
    result = run(service, now=NOW)

    assert result['status'] == 'COMPLETED'
    state = service.read_json(STATE)
    assert state['database']['projected_30_day_growth_bytes'] == projection
    assert service.read_json(state['last_weekly']['key'])['database'] == state['database']
    assert run(service, now=NOW + timedelta(minutes=30))['status'] == 'NOT_DUE'


def test_weekly_pdf_notification_is_sent_once(tmp_path, monkeypatch):
    import learning_observation_engine as legacy
    import notifier
    import public_report_store
    from learning_weekly_report import deliver
    service = StorageService(tmp_path, mode='local', database_url='')
    register_test_evidence(service, monkeypatch)
    monkeypatch.setattr(legacy, 'load_weekly_reports', lambda: [])
    published, sent = [], []
    monkeypatch.setattr(public_report_store, 'publish_durable_pdf', lambda record, data, **kwargs: published.append(data))
    monkeypatch.setattr(notifier, 'send_pushover_alert', lambda *args, **kwargs: (sent.append(args) or (True, None)))
    run(service, now=NOW)
    assert deliver(service, now=NOW)['state'] == 'SENT'
    assert deliver(service, now=NOW)['state'] == 'SENT'
    assert len(published) == len(sent) == 1
    assert published[0].startswith(b'%PDF')


def test_archive_plan_postgres_dry_run_and_byte_restore(pg, tmp_path):
    from tools.learning_archive_plan import export_archive, inventory, restore_files
    name = ROOT + 'runs/W01.json'
    value = {'value': 'blåbær'}
    pg.write_json(name, value)
    dry = inventory(pg)
    record = next(row for row in dry if row['name'] == name)
    assert 'payload' not in record and record['logical_bytes'] > 0
    archive = tmp_path / 'batch.gz'
    export_archive(archive, inventory(pg, archive=True))
    target = tmp_path / 'restore'
    assert restore_files(archive, target) >= 1
    import json
    assert json.loads((target / name).read_text()) == pg.read_json(name) == value


def test_real_nok_replay_reuses_strategy_and_keeps_ledger_private(storage, sealed, monkeypatch):
    from autonomous_portfolio import AutonomousParameters
    from services.restart_trading import replay_autonomy_sessions
    from test_restart_trading import candidate, evidence, trading_week_start

    monkeypatch.setenv('APP_ENVIRONMENT', 'test')
    draft = prepare(storage, sealed)
    original = deepcopy(draft)
    monday = trading_week_start(datetime.fromisoformat(draft['start_at']))
    packet = []
    for offset, price in ((0, 100), (3, 100), (4, 80)):
        stamp = (monday + timedelta(days=offset)).isoformat()
        packet.append({'decision_at': stamp, 'session': stamp[:10], 'quotes': evidence(stamp, price=price),
                       'candidates': [candidate(stamp, price=price)], 'liquidity_shares': {'TEST': 100000}})
    profile = asdict(AutonomousParameters())
    production = replay_autonomy_sessions(draft, packet, profile)
    conservative = replay_autonomy_sessions(draft, packet, {**profile, 'maximum_position_pct': 2.5})
    assert production == replay_autonomy_sessions(draft, packet, profile)
    assert sum(day['trades'] for day in production) == 2
    assert sum(day['cost_nok'] for day in production) == 20
    assert production[-1]['closed_pnl_nok'][0] < conservative[-1]['closed_pnl_nok'][0] < 0
    assert draft == original


def test_registry_proposes_only_conservative_position_risk_and_score_variants():
    assert PARAMETERS['maximum_position_pct'].candidates(3.0) == [2.75, 2.5]
    assert PARAMETERS['minimum_investment_score'].candidates(73.0) == [74.0, 75.0]
    assert PARAMETERS['daily_loss_limit_pct'].candidates(.1) == []
    source = (Path(__file__).parents[1] / 'scheduled_runner.py').read_text()
    assert 'run_learning_maintenance(' not in source and 'run_shadow_job(' not in source


def test_archive_deduplicates_same_session_without_discarding_other_sessions(tmp_path, monkeypatch):
    import learning_runtime as runtime
    service = StorageService(tmp_path, mode='local', database_url='')
    monkeypatch.setattr(runtime, 'storage', lambda: service)
    frame = {'engine': 'AUTONOMY', 'run_id': '1', 'config': {'initial_cash': 500000},
             'at': '2026-12-09T12:00:00+00:00', 'candidates': []}
    assert runtime.archive(frame)['status'] == 'CAPTURED'
    assert runtime.archive(dict(frame, run_id='2'))['status'] == 'DUPLICATE_CONTENT'
    assert runtime.archive(dict(frame, run_id='3', at='2026-12-10T12:00:00+00:00'))['status'] == 'CAPTURED'
    assert runtime.coverage()['deduplicated_frames'] == 1
    assert runtime.coverage()['avoided_payload_bytes'] > 0


def test_governance_has_no_automatic_mutation_and_old_endpoint_cannot_bypass(tmp_path, monkeypatch):
    import autonomy_parameter_governance as governance
    import learning_weekly_runtime as runtime
    from autonomous_portfolio import AutonomousParameters
    service = StorageService(tmp_path, mode='local', database_url='')
    profile = asdict(AutonomousParameters())
    monkeypatch.setattr(runtime, 'production_profile', lambda _: (profile, 'strategy'))
    monkeypatch.setattr(governance, '_storage', lambda: service)
    monkeypatch.setattr(governance, 'snapshot', lambda: service.read_json(governance.KEY))
    monkeypatch.setattr(governance, 'now', lambda: NOW)
    service.write_json(governance.KEY, profile)
    from learning_source_intake import INDEX
    from learning_source_replay import forward_calendar
    frozen = NOW - timedelta(days=70)
    days = forward_calendar(['NORGE'], frozen.isoformat())
    sources = {day: f'sources/{day}.json' for day in days}
    campaign = {'id': 'reviewed-campaign', 'markets': ['NORGE'], 'history': ['sources/history.json'],
                'forward': sources}
    history = {'campaign_id': campaign['id'], 'history_packet_sha256': checksum(campaign['history']),
               'frozen_at': frozen.isoformat()}
    history_key = runtime.dataset_key(history)
    service.write_json(INDEX, {'campaign': campaign})
    service.write_json(history_key, history)
    receipt = {'history_key': history_key, 'campaign_id': campaign['id'], 'shadow_frozen_at': frozen.isoformat(),
               'shadow_rows': [{'session': day} for day in days], 'shadow_packet_sha256': checksum(list(sources.values()))}
    key = runtime.dataset_key(receipt)
    service.write_json(key, receipt)
    service.write_json(runtime.INPUTS, {'maximum_position_pct': key})
    row = {'status': 'KLAR FOR BRUKERVURDERING', 'before': 3.0, 'after': 2.75,
           'strategy_id': 'strategy', 'config_sha256': checksum(profile),
           'tested_at': NOW.isoformat(), 'shadow': {'end': NOW.date().isoformat()},
           'shadow_sha256': 'shadow-sha', 'historical_sha256': 'history-sha',
           'reason': 'Kvalifisert test', 'evidence_key': key}
    service.write_json(STATE, {'latest': {'rows': {'maximum_position_pct': row}}})
    decide = governance.decide_learning_evidence
    monkeypatch.setenv('LEARNING_2_MODE', 'governed')
    with pytest.raises(PermissionError):
        decide('maximum_position_pct', row['evidence_key'], 'APPROVE', actor='operator')
    unbound = {**receipt, 'shadow_rows': receipt['shadow_rows'][1:]}
    unbound_key = runtime.dataset_key(unbound)
    service.write_json(unbound_key, unbound)
    service.write_json(runtime.INPUTS, {'maximum_position_pct': unbound_key})
    service.write_json(STATE, {'latest': {'rows': {'maximum_position_pct': {**row, 'evidence_key': unbound_key}}}})
    with pytest.raises(ValueError, match='Kildereferansen'):
        decide('maximum_position_pct', unbound_key, 'APPROVE', actor='operator', confirmed=True)
    service.write_json(runtime.INPUTS, {'maximum_position_pct': key})
    service.write_json(STATE, {'latest': {'rows': {'maximum_position_pct': row}}})
    record = decide('maximum_position_pct', key, 'DEFER', actor='operator')
    assert service.read_json(governance.KEY)['maximum_position_pct'] == 3.0
    with pytest.raises(ValueError):
        governance.decide(record['proposal_id'], 'APPROVE', actor='operator', confirmed=True)
    monkeypatch.delenv('LEARNING_2_MODE')
    with pytest.raises(PermissionError, match='Shadow Mode'):
        decide('maximum_position_pct', row['evidence_key'], 'APPROVE', actor='operator', confirmed=True)
    monkeypatch.setenv('LEARNING_2_MODE', 'governed')
    decide('maximum_position_pct', row['evidence_key'], 'APPROVE', actor='operator', confirmed=True)
    updated = service.read_json(governance.KEY)
    assert updated['maximum_position_pct'] == 2.75
    assert updated['minimum_investment_score'] == 73.0
    assert updated['_governance']['history'][-1]['source'] == 'LEARNING_2_APPROVAL'
    governance.rollback(actor='operator', confirmed=True)
    assert service.read_json(governance.KEY)['maximum_position_pct'] == 3.0


def test_supervisor_terminates_timed_out_worker_without_erasing_checkpoint(tmp_path, monkeypatch):
    import subprocess
    import learning_worker_scheduler as supervisor
    from services import storage_service
    service = StorageService(tmp_path, mode='local', database_url='')
    monkeypatch.setattr(storage_service, 'get_storage_service', lambda: service)
    service.write_json(STATE, {'job': {'status': 'RUNNING', 'rows': {'current': 'saved'}}})

    class TimeoutOnce:
        stopped = False

        def wait(self, timeout=None):
            if not self.stopped:
                raise subprocess.TimeoutExpired('worker', timeout)
            return 0

        def terminate(self):
            self.stopped = True

    monkeypatch.setattr(supervisor.subprocess, 'Popen', lambda *a, **kw: TimeoutOnce())
    assert supervisor.run()['status'] == 'TIMEOUT_CHECKPOINT_RETAINED'
    assert service.read_json(STATE)['job']['rows'] == {'current': 'saved'}


def test_report_delay_and_realized_effect_use_authoritative_net_read_model(tmp_path, monkeypatch):
    from learning_operational_metrics import required_delivery, realized_change
    from services import restart_ui_snapshot
    service = StorageService(tmp_path, mode='local', database_url='')
    planned = NOW - timedelta(hours=6)
    rows = [{'job_id': 'MI-REQUIRED-EVENING', 'planned_at': planned.isoformat(),
             'completed_at': (planned + timedelta(minutes=minutes)).isoformat(), 'pushover_sent': True}
            for minutes in (239, 192)]
    service.write_json('market_intelligence/job_history.json', rows)
    assert required_delivery(service, NOW) == {'window_days': 7, 'delivered_count': 1,
                                               'median_minutes': 192.0, 'maximum_minutes': 192.0}
    changed = NOW - timedelta(days=29)
    source = {'sha256': 'verified', 'verified_at': NOW.isoformat(), 'data': {'nav_history': [
        {'at': (changed + timedelta(days=i)).isoformat(), 'net_return_pct': i * .1, 'nav_nok': 500000 + i}
        for i in range(-30, 30) if (changed + timedelta(days=i)).weekday() < 5]}}
    monkeypatch.setattr(restart_ui_snapshot, 'read', lambda *args, **kwargs: source)
    effect = realized_change(service, [{'source': 'LEARNING_2_APPROVAL', 'status': 'APPLIED',
                                        'timestamp': changed.isoformat(), 'change_id': 'PC-test'}], NOW)
    assert effect['status'] == 'OBSERVERT NETTO NOK'
    assert effect['before_observations'] == effect['after_observations'] == 20
    assert effect['nav_source_sha256'] == 'verified'


def test_source_packet_rejects_lookahead_and_missing_cycles(monkeypatch):
    from learning_replay_evidence import validate_sessions
    import market_hours
    import scanner_fresh_quote
    monkeypatch.setattr(market_hours, 'market_status', lambda *args, **kwargs: {'is_open': True})
    monkeypatch.setattr(scanner_fresh_quote, 'validate_execution_quote', lambda *args, **kwargs: (True, ''))
    base = rows(1)[0]
    stamp = base['decision_at']
    quote = {'price': 102, 'observed_at': stamp, 'source': 'documented tape', 'adjustment': 'raw',
             'cost_policy': {'slippage': {'source_ref': 'verified cost schedule'}}}
    cycle = {'decision_at': stamp, 'quotes': {'TEST': quote}, 'liquidity_shares': {'TEST': 26000},
             'liquidity_observed_at': {'TEST': stamp}, 'venues': {'TEST': 'Norge'}, 'candidates': [
                 {'ticker': 'TEST', 'decision_input_at': stamp, 'investment_score': 83,
                  'risk_score': 40, 'data_quality_score': 95}]}
    packet = {**base, 'coverage': 'COMPLETE_NO_CORPORATE_ACTIONS', 'corporate_actions': [],
              'regime_observed_at': stamp, 'expected_cycle_times': [stamp], 'cycles': [cycle]}
    validate_sessions([packet], now=NOW)
    with pytest.raises(ValueError, match='mangler i perioden'):
        validate_sessions([{**packet, 'expected_cycle_times': [stamp, base['closed_at']]}], now=NOW)
    cycle['liquidity_observed_at']['TEST'] = base['closed_at']
    with pytest.raises(ValueError, match='likviditet før beslutning'):
        validate_sessions([packet], now=NOW)


def test_weekly_cutover_reuses_a_delivered_legacy_report(tmp_path, monkeypatch):
    import learning_observation_engine as legacy
    import notifier
    import public_report_store
    from learning_weekly_report import deliver
    service = StorageService(tmp_path, mode='local', database_url='')
    register_test_evidence(service, monkeypatch)
    run(service, now=NOW)
    week = scheduled_slot(NOW)[0]
    monkeypatch.setattr(legacy, 'load_weekly_reports', lambda: [
        {'week_key': week, 'notification': {'sent': True}, 'public_report_token': 'legacy-token',
         'public_pdf_name': 'old.pdf'}])
    monkeypatch.setattr(public_report_store, 'publish_durable_pdf', lambda *a, **k: pytest.fail('Duplicate PDF'))
    monkeypatch.setattr(notifier, 'send_pushover_alert', lambda *a, **k: pytest.fail('Duplicate alert'))
    record = deliver(service, now=NOW)
    assert record['state'] == 'ALREADY_NOTIFIED'
    assert record['public_report_token'] == 'legacy-token'


def test_worker_observation_logging_does_not_overwrite_scheduler_marker(monkeypatch, capsys):
    import learning_observation_engine as engine
    import runtime_breadcrumbs
    monkeypatch.setenv('LEARNING_WORKER_PHASE_LOG_ONLY', '1')
    monkeypatch.setattr(runtime_breadcrumbs, 'mark_breadcrumb', lambda *a, **k: pytest.fail('Shared scheduler write'))
    engine._breadcrumb('learning:maintenance:daily')
    assert 'learning:maintenance:daily' in capsys.readouterr().out


def test_staged_history_audit_resumes_without_missing_legacy_fallback(tmp_path, monkeypatch):
    import learning_runtime as archive
    import staged_entry_history_audit as staging
    service = StorageService(tmp_path, mode='local', database_url='')
    monkeypatch.setattr(archive, 'storage', lambda: service)
    legacy = {'run_id': 'legacy', 'pipeline': {'candidates': []}, 'at': '2026-12-07T12:00:00+00:00'}
    service.write_json(staging.FRAME_KEY, [legacy])
    for frame in (legacy, {**legacy, 'run_id': 'new', 'at': '2026-12-08T12:00:00+00:00'}):
        archive.archive(dict(frame, engine='SUPER_PORTFOLIO', config={'initial_cash': 500000}))
    first = staging.run_once(service=service, limit=1)
    assert first['total'] == 1 and first['pending'] == 1
    second = staging.run_once(service=service, limit=1)
    assert second['total'] == 2 and second['pending'] == 0
    assert staging.run_once(service=service) == second


def test_strict_replay_timestamp_check_preserves_historical_reader():
    from learning_runtime import validate
    frame = {'at': '2026-12-08T12:00:00+00:00', 'config': {'initial_cash': 500000},
             'candidates': [{'raw': {'market_data_at': '2026-12-08T13:00:00+00:00'}}]}
    frame['sha256'] = checksum(frame)
    assert validate(frame).hour == 12
    with pytest.raises(ValueError, match='Future or undated'):
        validate(frame, strict=True)


def test_research_opening_can_precede_a_new_draft_but_cannot_activate(storage, sealed, monkeypatch):
    from autonomous_portfolio import AutonomousParameters
    from services import restart_trading as trading, production_restart as control
    from test_restart_trading import candidate, evidence, trading_week_start

    monkeypatch.setenv('APP_ENVIRONMENT', 'test')
    draft = prepare(storage, sealed)
    start = datetime.fromisoformat(draft['start_at'])
    historical = trading_week_start(start - timedelta(days=180))
    assert historical < start
    stamp = historical.isoformat()
    opening = trading.learning_replay_opening(draft, stamp)
    assert opening['start_at'] == stamp and opening['research_only']
    assert opening['source_preparation_sha256'] == draft['preparation_sha256']
    assert storage.read_json('simulation_restarts/' + draft['period_id'] + '/bundle.json') == draft
    result = trading.replay_autonomy_sessions(opening, [
        {'decision_at': stamp, 'session': stamp[:10], 'quotes': evidence(stamp),
         'candidates': [candidate(stamp)], 'liquidity_shares': {'TEST': 100000}}],
        asdict(AutonomousParameters()))
    assert len(result) == 1
    storage.write_json('simulation_restarts/' + draft['period_id'] + '/bundle.json', opening)
    with pytest.raises(ValueError, match='Research openings cannot request production activation'):
        control.request(draft['period_id'], 'autonomy', actor='test', approval_ref='test', at=stamp,
                        restore_review={}, settings={}, cost_policy={}, storage=storage)


@pytest.mark.parametrize('backend', ['local', 'pg'])
def test_source_worker_checkpoints_folds_and_waits_for_every_frozen_forward_day(tmp_path, monkeypatch, backend, request):
    from autonomous_portfolio import AutonomousParameters
    import learning_source_intake as intake
    import learning_source_replay as replay
    from learning_weekly_runtime import INPUTS
    monkeypatch.setenv('APP_RUNTIME_ROOT', str(tmp_path))
    service = (request.getfixturevalue('pg') if backend == 'pg'
               else StorageService(tmp_path, mode='local', database_url=''))
    config = asdict(AutonomousParameters())
    profile = (config, 'strategy')
    monkeypatch.setattr(replay, 'production_profile', lambda _: profile)
    monkeypatch.setattr(intake, 'production_profile', lambda _: profile)
    monkeypatch.setattr(replay, 'MIN_SESSIONS', 2)
    monkeypatch.setattr(intake, 'MIN_SESSIONS', 2)
    monkeypatch.setattr(intake, 'validate_sessions', lambda *a, **kw: None)
    monkeypatch.setattr('services.restart_trading.learning_replay_opening', lambda *a: None)

    historical = rows(6)
    for row in historical:
        row['cycles'] = [{'venues': {'TEST': 'USA'}}]
    packet = {'strategy_id': 'strategy', 'config_sha256': checksum(config), 'sessions': historical,
              'expected_sessions': [row['session'] for row in historical]}
    monkeypatch.setattr(intake, 'market_dates', lambda *a: packet['expected_sessions'])
    identifier = intake.stage_history(service, packet, {'draft': 'fixture'}, now=NOW)
    assert intake.stage_history(service, packet, {'draft': 'fixture'}, now=NOW) == identifier

    calls, amounts = [], []
    def simulated_arm(draft, sessions, parameters):
        amounts.append(parameters[next(iter(PARAMETERS))])
        return sessions

    def paired(packet, draft, parameter, config, *, replay_arm, sensitivity, **kwargs):
        sessions = packet['sessions']
        replay_arm(draft, sessions, config)
        replay_arm(draft, sessions, {**config, parameter: config[parameter]+1})
        if sensitivity:
            replay_arm(draft, sessions, {**config, parameter: config[parameter]+2})
        calls.append((packet['expected_sessions'], sensitivity))
        return sessions, sessions if sensitivity else []

    monkeypatch.setattr(replay, '_replay_days', simulated_arm)
    monkeypatch.setattr(replay, 'process_time', lambda: 36)
    monkeypatch.setattr(replay, 'build_pairs', paired)

    name = next(iter(PARAMETERS))
    persisted = lambda: service.read_json(INPUTS, {}) or {}
    # The active pointer may still refer to a completed older deployment.
    service.write_json(INPUTS, {name: 'old.json'})
    service.write_json('old.json', {'strategy_id': 'prior', 'config_sha256': 'prior'})
    for part in (1, 2):
        assert replay.advance_one(service, now=NOW)['status'] == 'ARM_CHECKPOINTED'
        assert replay.advance_one(service, now=NOW)['status'] == 'ARM_CHECKPOINTED'
        assert replay.advance_one(service, now=NOW)['folds'] == part
    assert replay.advance_one(service, now=NOW)['status'] == 'ARM_CHECKPOINTED'
    assert replay.advance_one(service, now=NOW)['status'] == 'ARM_CHECKPOINTED'
    assert replay.advance_one(service, now=NOW)['status'] == 'EVIDENCE_PUBLISHED'
    assert amounts == [73.0, 74.0, 75.0] * 3
    key = persisted()[name]
    assert len(calls) == 3 and key != 'old.json'
    assert len(service.read_json(key)['rows']) == 6
    service.write_json(STATE, {'latest': {'rows': {name: {'status': 'KLAR FOR SKYGGESTEST', 'evidence_key': key,
                                                         'tested_at': NOW.isoformat()}}}})
    forward = ['2026-12-14', '2026-12-15']
    monkeypatch.setattr(replay, 'forward_calendar', lambda markets, frozen: forward)
    monkeypatch.setattr(intake, 'verify_forward_journal',
                        lambda *args: {'period_id': 'fixture', 'events': [{'sequence': 4, 'sha256': 'fixture'}]})
    def forward_row(day):
        return {**historical[0], 'session': day, 'observed_at': day + 'T10:00:00+00:00'}
    scan = NOW + timedelta(days=8)
    late = intake.stage_forward(service, forward_row(forward[1]), now=scan)
    assert intake.stage_forward(service, forward_row(forward[1]), now=scan) == late
    # Keep other parameters already examined while this one waits for its first day.
    service.write_json(INPUTS, {parameter: key for parameter in PARAMETERS})
    status = replay.advance_one(service, now=scan)
    assert status['waiting'][name] == {'received': 1, 'next_missing': forward[0]}
    assert len(calls) == 3
    intake.stage_forward(service, forward_row(forward[0]), now=scan)
    assert replay.advance_one(service, now=scan)['status'] == 'ARM_CHECKPOINTED'
    assert replay.advance_one(service, now=scan)['phase'] == 'shadow'
    shadow = service.read_json(persisted()[name])
    assert shadow['history_key'] == key and shadow['shadow_frozen_at'] == NOW.isoformat()
    assert calls[-1] == (forward, False)
    assert service.read_json('autonomous_portfolio/parameters.json', None) is None


def test_forward_source_requires_exact_journal_inputs_and_complete_run_sequence(monkeypatch):
    from services import production_restart
    from services.economic_opening import digest
    from learning_source_intake import verify_forward_journal
    config = {'maximum_position_pct': 3.0}
    stamp = '2026-12-09T10:00:00+00:00'
    quote = {'price': 100, 'observed_at': stamp}
    candidate = {'ticker': 'TEST', 'investment_score': 87}
    request = {'at': stamp, 'settings': config, 'evidence': {'TEST': quote}, 'strategy_input': [candidate]}
    payload = {'at': stamp, 'request': request, 'request_sha256': digest(request),
               'result': {'execution_integrity': {'ok': True}}}
    events = [{'kind': 'STRATEGY_RUN', 'payload': payload, 'sequence': 4, 'hash': 'journal-hash'}]
    journal = {'period_id': 'active', 'accounts': {'autonomy': {'events': events}}}
    monkeypatch.setattr(production_restart, 'selected', lambda *args, **kwargs: {'bundle': journal})
    cycle = {'decision_at': stamp, 'quotes': {'TEST': {**quote, 'adjustment': 'raw'}},
             'candidates': [{**candidate, 'decision_input_at': stamp}]}
    row = {'session': '2026-12-09', 'cycles': [cycle]}
    assert verify_forward_journal(None, row, config)['events'] == [{'sequence': 4, 'sha256': 'journal-hash'}]
    with pytest.raises(ValueError, match='ikke alle'):
        verify_forward_journal(None, {**row, 'cycles': []}, config)
    from learning_source_intake import compact_forward_row
    compact = compact_forward_row(row)
    hydrated, provenance = verify_forward_journal(None, compact, config, reviewed_sha256=checksum(row['cycles']))
    assert hydrated == row and provenance['period_id'] == 'active'
    with pytest.raises(ValueError, match='kildemanifestet'):
        verify_forward_journal(None, compact, config, reviewed_sha256='a' * 64)
    cycle['quotes']['TEST']['price'] = 101
    with pytest.raises(ValueError, match='avviker'):
        verify_forward_journal(None, row, config)


def test_compact_forward_document_restores_exact_immutable_journal_input(monkeypatch):
    from services import restart_payload_archive
    from services.economic_opening import digest
    from learning_source_intake import _forward_document, restore_forward_cycles

    timestamp = '2026-12-09T10:00:00+00:00'
    candidate = {'ticker': 'TEST', 'investment_score': 87}
    request = {'evidence': {'TEST': {'price': 100}}, 'strategy_input': [candidate]}
    payload = {'request': request}
    event = {'sequence': 4, 'previous_hash': 'previous', 'kind': 'STRATEGY_RUN', 'payload': payload}
    fingerprint = 'a' * 64
    ref = {'__restart_payload__': 'SHA256_JSON_V1',
           'key': f'simulation_restarts/active/payloads/{fingerprint}.json',
           'sha256': fingerprint, 'uncompressed_bytes': 300}
    journal = {'period_id': 'active', 'events': [{'sequence': 4, 'previous_hash': 'previous',
                                                 'payload': ref, 'sha256': digest(event)}]}
    row = {'session': '2026-12-09', 'cycles': [{'decision_at': timestamp,
            'candidates': [{**candidate, 'decision_input_at': timestamp}],
            'quotes': {'TEST': {'price': 100, 'adjustment': 'raw'}}}]}
    stored = _forward_document(row, journal)
    assert 'candidates' not in stored['cycles'][0] and 'quotes' not in stored['cycles'][0]
    monkeypatch.setattr(restart_payload_archive, 'make_loader', lambda *a, **kw: lambda reference: payload)
    assert restore_forward_cycles(None, stored)['cycles'] == row['cycles']
    request['evidence']['TEST']['price'] = 102
    with pytest.raises(ValueError, match='avviker'):
        restore_forward_cycles(None, stored)


@pytest.mark.parametrize('backend', ['local', 'postgres'])
def test_reviewed_forward_queue_retries_without_recopying_and_expires(tmp_path, monkeypatch, request, backend):
    import learning_source_intake as intake
    service = request.getfixturevalue('pg') if backend == 'postgres' else StorageService(
        tmp_path, mode='local', database_url='')
    config = {'minimum_investment_score': 73}
    campaign = {'id': 'campaign', 'strategy_id': 'strategy', 'config_sha256': checksum(config),
                'started_at': (NOW - timedelta(days=14)).isoformat(), 'forward': {}}
    service.write_json(intake.INDEX, {'campaign': campaign})
    monkeypatch.setattr(intake, 'production_profile', lambda _: (config, 'strategy'))
    stamp = (NOW - timedelta(days=5)).isoformat()
    day = stamp[:10]
    row = {'session': day, 'observed_at': stamp, 'cycles': [{'decision_at': stamp, 'decision_inputs_at': {}}]}
    source_hash = checksum(['reviewed cycle'])
    token = intake.enqueue_forward(service, row, source_hash, now=NOW)
    assert intake.enqueue_forward(service, row, source_hash, now=NOW) == token
    calls = []

    def verify(_service, source, selected_config, *, reviewed_sha256):
        calls.append(reviewed_sha256)
        assert source == row and selected_config == config
        if len(calls) == 1:
            raise intake.JournalNotReady('Venter på journal')
        return {**row, 'cycles': [{'decision_at': stamp, 'quotes': {}}]}, {'events': [{'sequence': 2}]}

    monkeypatch.setattr(intake, 'verify_forward_journal', verify)
    monkeypatch.setattr(intake, '_prepare_forward', lambda row, journal, *args: {**row, 'journal': journal})
    assert intake.advance_forward_queue(service, now=NOW) == 'WAITING_FOR_NOK_JOURNAL'
    assert intake.advance_forward_queue(service, now=NOW + timedelta(hours=1)) is None
    assert intake.advance_forward_queue(service, now=NOW + timedelta(hours=6)) == 'FORWARD_SOURCE_PUBLISHED'
    assert calls == [source_hash, source_hash]
    assert service.read_json(intake.QUEUE_STATUS)['pending'] == 0
    assert intake.load_source(service, intake.active_campaign(service)['forward'][day])['journal']
    missing = {**row, 'session': (NOW - timedelta(days=4)).date().isoformat()}
    intake.enqueue_forward(service, missing, source_hash, now=NOW)
    assert intake.advance_forward_queue(service, now=NOW + timedelta(days=14)) == 'FORWARD_SOURCE_BLOCKED'
    assert 'utløp' in service.read_json(intake.QUEUE_STATUS)['blocked'][missing['session']]
    assert calls == [source_hash, source_hash]


def test_reviewed_source_envelope_covers_supplement_and_source_roles(tmp_path):
    import hashlib
    import json
    from learning_source_intake import compact_forward_row
    from tools.learning_replay_import import verify_sources

    def save(document):
        raw = json.dumps(document).encode()
        key = hashlib.sha256(raw).hexdigest()
        (tmp_path / key).write_bytes(raw)
        return key

    row = {'session': '2026-12-09', 'expected_cycle_times': ['stamp'],
           'coverage': 'COMPLETE_NO_CORPORATE_ACTIONS', 'source_refs': {'universe': save({'universe': 'source'})},
           'cycles': [{'decision_at': 'stamp', 'liquidity_shares': {'TEST': 10},
                       'candidates': [{'ticker': 'TEST', 'decision_input_at': 'stamp'}], 'quotes': {}}]}
    decision = save({'contract': 'learning-2/decision-source-v2', 'sessions': {row['session']: {
        'cycle_times': ['stamp'], 'coverage': row['coverage'], 'cycle_data_sha256': checksum(row['cycles']),
        'envelope_sha256': checksum(compact_forward_row(row)),
    }}})
    row['source_refs']['decision_inputs'] = decision
    assert verify_sources([row], tmp_path, production_intake=True)[row['session']] == checksum(row['cycles'])
    supplement = deepcopy(compact_forward_row(row))
    verify_sources([supplement], tmp_path, supplemental=True, production_intake=True)
    supplement['cycles'][0]['liquidity_shares']['TEST'] += 1
    with pytest.raises(ValueError, match='avviker fra manifestet'):
        verify_sources([supplement], tmp_path, supplemental=True, production_intake=True)


@pytest.mark.parametrize('backend', ['local', 'postgres'])
def test_prospective_days_keep_authoritative_references_and_are_not_admitted(tmp_path, monkeypatch, request, backend):
    from learning_prospective import PREFIX, STATUS, advance
    from learning_source_intake import active_campaign
    from services import production_restart
    from services.economic_opening import digest

    service = request.getfixturevalue('pg') if backend == 'postgres' else StorageService(
        tmp_path, mode='local', database_url='')
    stamp = '2026-12-14T10:00:00+00:00'
    execution = {'at': stamp, 'run_id': 'ordinary', 'settings': {'minimum_investment_score': 73.0},
                 'evidence': {'TEST': {'price': 100}},
                 'strategy_input': [{'ticker': 'TEST', 'investment_score': 87}]}
    events = [
        {'kind': 'FILL', 'hash': 'fill', 'sequence': 1, 'payload': {'at': stamp}},
        {'kind': 'STRATEGY_RUN', 'hash': 'run', 'sequence': 2, 'payload': {'at': stamp, 'request': execution,
            'request_sha256': digest(execution), 'result': {'execution_integrity': {'ok': True}, 'decisions': []}}},
    ]
    chosen = {'pointer': {'period_id': 'period'}, 'bundle': {'period_id': 'period'},
              'events_on_day': events}
    calls = []
    def selected(*args, **kwargs):
        calls.append(kwargs)
        return nullcontext(chosen)
    monkeypatch.setattr(production_restart, 'selected_snapshot', selected)
    assert advance(service, now=NOW)['status'] == 'COLLECTION_STARTED'
    assert advance(service, now=NOW + timedelta(days=1))['status'] == 'WAITING_FOR_CLOSED_DAY'
    assert advance(service, now=NOW + timedelta(days=2))['status'] == 'DAY_RECORDED'
    assert advance(service, now=NOW + timedelta(days=2))['status'] == 'WAITING_FOR_CLOSED_DAY'
    assert len(calls) == 1 and str(calls[0]['event_day']) == '2026-12-14'
    row = service.read_json(PREFIX + '2026-12-14.json')
    assert row['quality'] == 'OBSERVERT'
    assert row['runs'][0]['request_sha256'] == digest(execution)
    assert row['runs'][0]['preparation_key'].startswith('autonomous_portfolio/nok_preparation/')
    assert row['outcome_events'][0]['sha256'] == 'fill'
    assert 'MANGLER_UAVHENGIG_UNIVERSDEKNING' in row['issues']
    assert service.read_json(STATUS)['days'] == 1
    assert active_campaign(service) is None


def test_prospective_collector_preserves_expired_day_without_selecting_later_input(tmp_path, monkeypatch):
    from learning_prospective import PREFIX, STATUS, advance
    from services import production_restart
    service = StorageService(tmp_path, mode='local', database_url='')
    assert advance(service, now=NOW)['status'] == 'COLLECTION_STARTED'
    monkeypatch.setattr(production_restart, 'selected_snapshot', lambda *a, **kw: pytest.fail('Expired day must not scan journal'))
    result = advance(service, now=NOW + timedelta(days=16))
    assert result['quality'] == 'UFULLSTENDIG'
    assert service.read_json(PREFIX + '2026-12-14.json')['issues'] == ['UTLØPT_INNSAMLINGSFRIST']
    assert service.read_json(STATUS)['next_day'] == '2026-12-15'


def test_shadow_preflight_requires_verified_production_route(tmp_path, monkeypatch):
    import learning_worker_scheduler as worker
    from services import production_restart

    monkeypatch.setenv('APP_ENVIRONMENT', 'production')
    monkeypatch.setenv('LEARNING_2_MODE', 'governed')
    with pytest.raises(ValueError, match='aktiv Shadow Mode'):
        worker.preflight()
    monkeypatch.setenv('LEARNING_2_MODE', 'shadow')
    monkeypatch.delenv('NOK_APPROVAL_CERTIFICATE', raising=False)
    with pytest.raises(ValueError, match='NOK_APPROVAL_CERTIFICATE'):
        worker.preflight()
    for key in ('DATABASE_URL', 'NOK_DEPLOYMENT_ID', 'NOK_APPROVAL_CERTIFICATE',
                'NOK_APPROVAL_CERT_SHA256', 'PUSHOVER_APP_TOKEN', 'PUSHOVER_USER_KEY', 'REPORT_PUBLIC_BASE_URL'):
        monkeypatch.setenv(key, 'fixture')
    service = StorageService(tmp_path, mode='local', database_url='')
    with pytest.raises(ValueError, match='PostgreSQL'):
        worker.preflight(service)
    monkeypatch.setattr(service, 'using_postgres', lambda: True)
    monkeypatch.setattr(service, 'allow_local_fallback', False)
    monkeypatch.setattr(production_restart, 'selected_snapshot', lambda *a, **kw: nullcontext(None))
    with pytest.raises(ValueError, match='autoritativ'):
        worker.preflight(service)
    bundle = {'accounts': {'autonomy': {'events': [{}]}}}
    monkeypatch.setattr(production_restart, 'selected_snapshot', lambda *a, **kw: nullcontext({'bundle': bundle}))
    assert worker.preflight(service) == {'status': 'READY', 'mode': 'SHADOW', 'journal_events': 1}
