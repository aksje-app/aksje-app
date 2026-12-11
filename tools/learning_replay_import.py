"""Run cost-net research against reviewed local evidence and publish compact receipts."""
import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import resource
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', MKL_NUM_THREADS='1')


def verify_sources(sessions, directory, *, supplemental=False, production_intake=False):
    references = {digest for row in sessions for digest in row['source_refs'].values()}
    if len(references) > 2000:
        raise ValueError('For mange kildereferanser')
    decision_sources = {}
    for digest in sorted(references):
        if not digest or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
            raise ValueError('Ugyldig kildereferanse')
        source = directory / digest
        if source.is_symlink() or source.stat().st_size > 32 * 1024**2:
            raise ValueError('Ugyldig kildedokument')
        with source.open('rb') as file:
            from hashlib import file_digest
            actual = file_digest(file, 'sha256').hexdigest()
        if actual != digest:
            raise ValueError('Kildedokument samsvarer ikke med manifestet')
    import json
    from learning_experiments import checksum
    from learning_source_intake import compact_forward_row
    contract = 'learning-2/decision-source-v2' if production_intake else 'learning-2/decision-source-v1'
    reviewed = {}
    for row in sessions:
        decision_digest = row['source_refs']['decision_inputs']
        if decision_digest not in decision_sources:
            document = json.loads((directory / decision_digest).read_bytes())
            if document.get('contract') not in {contract, 'learning-2/decision-source-v2'}:
                raise ValueError('Mangler versjonert beslutningsmanifest')
            decision_sources[decision_digest] = document['sessions']
        expected = decision_sources[decision_digest].get(row['session'])
        fingerprint = (expected or {}).get('cycle_data_sha256', '')
        if (not expected or expected.get('cycle_times') != row['expected_cycle_times']
                or len(fingerprint) != 64 or any(c not in '0123456789abcdef' for c in fingerprint)
                or (not supplemental and fingerprint != checksum(row['cycles']))
                or expected.get('coverage') != row['coverage']):
            raise ValueError('Beslutningsbanen samsvarer ikke med det verifiserte kildemanifestet')
        if production_intake:
            compact = row if supplemental else compact_forward_row(row)
            # Exclude the manifest's own hash from the normalized envelope.
            envelope = {**compact, 'source_refs': {role: value for role, value in compact['source_refs'].items()
                                                    if role != 'decision_inputs'}}
            if expected.get('envelope_sha256') != checksum(envelope):
                raise ValueError('Øktens øvrige kilder, avgrensninger eller supplement avviker fra manifestet')
        reviewed[row['session']] = fingerprint
    return reviewed


def main():
    from learning_evidence import CONTRACT, MIN_SESSIONS, at
    from learning_experiments import checksum
    from learning_parameter_registry import PARAMETERS
    from learning_replay_evidence import build_pairs, read_packet
    from learning_weekly_runtime import INPUTS, STATE, production_profile, register_evidence
    from services.storage_service import get_storage_service

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['history', 'shadow'])
    parser.add_argument('parameter', choices=PARAMETERS)
    parser.add_argument('packet', type=Path)
    parser.add_argument('draft', type=Path)
    parser.add_argument('sources', type=Path, help='Directory of immutable, reviewed source documents named by SHA-256')
    parser.add_argument('--publish', action='store_true')
    args = parser.parse_args()
    if args.phase == 'shadow' and args.publish:
        parser.error('Skyggeresultater publiseres bare av arbeideren etter verifisering mot NOK-journalen.')
    resource.setrlimit(resource.RLIMIT_AS, (1280 * 1024**2, 1280 * 1024**2))
    resource.setrlimit(resource.RLIMIT_CPU, (240, 245))
    service = get_storage_service()
    config, strategy = production_profile(service)
    if strategy.endswith(':ukjent'):
        raise ValueError('Sett SOURCE_COMMIT til den verifiserte deploycommiten før replay')
    key = (service.read_json(INPUTS, {}) or {}).get(args.parameter)
    prior = service.read_json(key) if key else {}
    packet, packet_hash = read_packet(args.packet)
    draft, draft_hash = read_packet(args.draft)
    sessions = packet['sessions']
    now = datetime.now(timezone.utc)
    if args.phase == 'history':
        if prior.get('strategy_id') == strategy and prior.get('config_sha256') == checksum(config):
            raise ValueError('Eksisterende historisk holdout er låst for denne konfigurasjonen')
        if len(sessions) != MIN_SESSIONS * 3:
            raise ValueError('Historikken må ha tre låste sammenhengende perioder')
        after = None
    else:
        latest = (service.read_json(STATE, {}) or {}).get('latest') or {}
        outcome = latest.get('rows', {}).get(args.parameter) or {}
        if (not prior or prior.get('shadow_packet_sha256') or outcome.get('evidence_key') != key
                or outcome.get('status') not in {'KLAR FOR SKYGGESTEST', 'LOVENDE – KREVER MER TESTING'}
                or prior['draft_sha256'] != draft_hash or len(sessions) != MIN_SESSIONS):
            raise ValueError('Krever en låst, kvalifisert historisk plan og 40 nye handelsdager')
        after = at(outcome['tested_at'])
        if any(at(row['observed_at']) <= after for row in sessions):
            raise ValueError('Skyggedata må være observert etter historisk evaluering')
    verify_sources(sessions, args.sources)
    rows, sensitivity = build_pairs(packet, draft, args.parameter, config, strategy_id=strategy,
                                   now=now, after=after, sensitivity=args.phase == 'history')
    if args.phase == 'history':
        receipt = {'contract': CONTRACT, 'parameter': args.parameter, 'strategy_id': strategy,
                   'config_sha256': checksum(config), 'values': PARAMETERS[args.parameter].candidates(config[args.parameter]),
                   'frozen_at': datetime.now(timezone.utc).isoformat(), 'draft_sha256': draft_hash,
                   'history_packet_sha256': packet_hash, 'rows': rows, 'sensitivity': sensitivity}
    else:
        receipt = {field: prior[field] for field in ('contract', 'parameter', 'strategy_id',
                                                      'config_sha256', 'values', 'draft_sha256')}
        receipt.update(history_key=key, shadow_rows=rows, shadow_packet_sha256=packet_hash)
    print('Kvalifiserte økter:', len(rows), 'fingeravtrykk:', checksum(receipt))
    if args.publish:
        print(register_evidence(service, args.parameter, receipt, expected=key))


if __name__ == '__main__':
    main()
