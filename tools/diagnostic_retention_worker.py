"""Run allowlisted diagnostic and report retention independently of report generation."""
from datetime import datetime, timezone
import json
import os
import resource
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.diagnostic_retention import run
from services.database_maintenance import record_diagnostics
from services import report_run_retention
from services.storage_service import StorageService


def main():
    storage = StorageService(initialize_schema=False)
    apply = os.getenv('DIAGNOSTIC_RETENTION_APPLY') == 'true'
    started = datetime.now(timezone.utc)
    try:
        result = run(storage, enabled=apply, now=started)
    except Exception as error:
        if apply:
            _record(storage, {'status': 'FAILED', 'error_type': type(error).__name__})
        raise
    if apply:
        _record(storage, result)
    if report_run_retention.enabled():
        try:
            result['report_run_retention'] = report_run_retention.prune(
                storage=storage, source=report_run_retention.MAINTENANCE_SOURCE)
        except Exception as error:
            result['report_run_retention'] = {'state': 'FAILED', 'error_type': type(error).__name__}
    return result


def _record(storage, result):
    try:
        record_diagnostics(storage, result, applied=True, now=datetime.now(timezone.utc))
    except Exception as error:
        print(json.dumps({'maintenance_telemetry_error': type(error).__name__}), file=sys.stderr)


if __name__ == '__main__':
    resource.setrlimit(resource.RLIMIT_AS, (384 * 1024**2,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (35, 40))
    result = main()
    print(json.dumps(result))
    if (result.get('report_run_retention') or {}).get('state') == 'FAILED':
        sys.exit(1)
