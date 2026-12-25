from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from services.shadow_daily_guard import evaluate, send_daily_if_due
from services.learning_independent_verification import KEY as PRICES
from services.learning_measurement_audit import KEY as AUDIT


def test_guard_does_not_mark_missing_evaluations_green():
    now = datetime(2026, 10, 17, 14, tzinfo=timezone.utc)
    with patch("services.shadow_daily_guard.read_events", return_value=[]), patch(
        "services.shadow_daily_guard.read_json", return_value={}
    ):
        row = evaluate(now)
    assert row["status"] == "RØD"
    assert len(row["failures"]) == 3


def test_daily_monitoring_continues_after_original_seven_day_window():
    now = datetime(2026, 10, 24, 14, tzinfo=timezone.utc)
    with patch("services.shadow_daily_guard.read_json", return_value={}), patch(
        "services.shadow_daily_guard.evaluate", return_value={
            "date": "2026-10-24", "status": "GUL", "failures": [],
            "registrations": 1, "evaluations": 1, "active": 91,
            "matured": 0, "strategy_readiness": "NOT_VALIDATED",
            "production_changed": False,
            "learning_progress": {
                "replay_streams": {"AUTONOMY": {"frames": 12, "last_at": "2026-10-24T02:30:00Z"}}
            },
        }
    ), patch("notifier.send_pushover_alert", return_value=(True, "OK")) as sender, patch(
        "notifier.normalize_notification_result", return_value=(True, "OK")
    ), patch("services.shadow_daily_guard.write_json") as writer:
        result = send_daily_if_due(now=now)
    assert result["delivery_status"] == "SENT"
    assert "venter på første kontroll" in sender.call_args.args[0]
    assert writer.call_args.args[2]["2026-10-24"]["sent"] is True


def test_daily_message_uses_production_audit_and_withholds_pooled_return():
    now = datetime(2026, 12, 22, 11, 8, tzinfo=timezone.utc)
    data = {AUDIT: {'latest': {
        'status': 'UFULLSTENDIG', 'checked_at': '2026-12-22T03:07:27+00:00',
        'horizons': {'1': {'checked': 98}, '5': {'checked': 96, 'missing': 1},
                     '20': {'checked': 82, 'missing': 1}, '60': {}},
        'coverage': {'missing_source_labels': 276}, 'errors': {},
        'checked_pairs_20d': 0, 'registered_parameter_inputs': 0,
    }}, PRICES: {'latest': {
        'status': 'HISTORICAL_PAIR_GROSS_VERIFIED', 'checked_at': now.isoformat(),
        'prospective_pairs': 2, 'prospective_20d_pairs': 0,
        'prospective_20d_progress': [{'candidate': 'EQNR.OL', 'control': 'AKRBP.OL',
                                      'outcome_date': '2027-01-21', 'status': 'WAITING_FOR_20D_CLOSE'}],
        'evidence': {'mode': 'REPLAY', 'horizon_days': 20, 'independent_pair_difference_pp': '27.246243'},
    }}, 'controlled_learning/acceptance_latest.json': {
        'strategy_readiness': 'VALIDATED', 'evaluated_at': now.isoformat(),
    }}
    events = [{'at': now.isoformat(), 'event': 'OBSERVATIONS_REGISTERED', 'created': 1},
              {'at': now.isoformat(), 'event': 'OUTCOMES_EVALUATED', 'updated': 2}]
    progress = {'acceptance_fresh': True, 'measured_shadow_horizons': [
        {'horizon_days': day, 'measured_count': count, 'mean_return_pct': 6.47,
         'mean_excess_return_pct': 4.31} for day, count in [(1, 98), (5, 96), (20, 82), (60, 0)]]}
    with patch('services.shadow_daily_guard.read_json', side_effect=lambda k, p, d: data.get(k, d)), \
         patch('services.shadow_daily_guard.read_events', return_value=events), \
         patch('services.learning_progress.snapshot', return_value=progress), \
         patch('services.shadow_daily_guard.write_json'), \
         patch('notifier.send_pushover_alert', return_value=(True, 'HTTP 200')) as sender:
        result = send_daily_if_due(now=now)
        text = sender.call_args.args[0]
        assert result['status'] == 'GUL' and result['sent']
        assert text.startswith('Drift · ingen manglende kjøringer.\n\nDatakontroll 22.12.2026 · ufullstendig')
        assert '276 målinger etterprøvd · 2 forfalte mangler' in text
        assert '276 mangler full instrumentmerking' in text
        assert '0 dokumenterte kontrollpar. For tidlig å vurdere aksjeutvalget.' in text
        assert 'venter på registrerte datakilder' in text
        assert 'Nye observasjoner 1 · Nye målinger 2' in text and '98/96/82/0' in text
        assert '+4.31' not in text and len(text) < 900
        assert '2 koblede par · 0 med to 20-dagersmålinger' in text
        assert 'EQNR.OL og AKRBP.OL. Planlagt 20. børsdag 21.01.2027' in text
        assert '27,25' not in text

        outdated = send_daily_if_due(now=now + timedelta(days=5))
        assert not outdated['measurement_audit']['fresh']
        assert 'utdatert' in sender.call_args.args[0]
        assert '276 målinger etterprøvd' not in sender.call_args.args[0]


def test_daily_message_reports_actual_candidate_and_control_returns():
    from services.shadow_daily_guard import _message

    result = _message({'failures': [], 'independent_check': {
        'fresh': True, 'status': 'PROSPECTIVE_PAIR_GROSS_VERIFIED',
        'prospective_pairs': 2, 'prospective_20d_pairs': 1,
        'evidence': {'mode': 'PROSPECTIVE', 'horizon_days': 20, 'independent_pair_difference_pp': '-12.193822',
                     'instruments': [{'ticker': 'AAPL', 'external_prices': {'return_pct': '2.95'}},
                                     {'ticker': 'PLTR', 'external_prices': {'return_pct': '15.143822'}}]},
    }})
    assert 'AAPL +2,95 % · kontroll PLTR +15,14 % · forskjell -12,19 pp brutto' in result


def test_successful_delivery_records_receipt():
    now = datetime(2026, 10, 18, 14, tzinfo=timezone.utc)
    mocked = {"date": "2026-10-18", "status": "GUL", "failures": [],
              "registrations": 1, "evaluations": 1, "active": 91,
              "matured": 0, "strategy_readiness": "NOT_VALIDATED",
              "production_changed": False}
    with patch("services.shadow_daily_guard.read_json", return_value={}), patch(
        "services.shadow_daily_guard.evaluate", return_value=mocked
    ), patch("notifier.send_pushover_alert", return_value=(True, "OK")), patch(
        "notifier.normalize_notification_result", return_value=(True, "OK")
    ), patch("services.shadow_daily_guard.write_json") as writer:
        row = send_daily_if_due(now=now)
    assert row["sent"] is True
    assert writer.call_args.args[2]["2026-10-18"]["sent"] is True


def test_duplicate_suppression_not_counted_as_delivered():
    now = datetime(2026, 10, 18, 14, tzinfo=timezone.utc)
    mocked = {"date": "2026-10-18", "status": "GUL", "failures": [],
              "registrations": 1, "evaluations": 1, "active": 91,
              "matured": 0, "strategy_readiness": "NOT_VALIDATED",
              "production_changed": False}
    with patch("services.shadow_daily_guard.read_json", return_value={}), patch(
        "services.shadow_daily_guard.evaluate", return_value=mocked
    ), patch("notifier.send_pushover_alert", return_value=(True, "duplicate suppressed by durable fingerprint")), patch(
        "notifier.normalize_notification_result", return_value=(True, "duplicate suppressed by durable fingerprint")
    ), patch("services.shadow_daily_guard.write_json") as writer:
        row = send_daily_if_due(now=now)
    assert row["sent"] is False
    assert row["delivery_status"] == "DUPLICATE_SUPPRESSED"
    assert writer.call_args.args[2]["2026-10-18"]["sent"] is False
