"""Register reviewed inputs for unattended Learning 2.0 replay."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import resource
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from learning_replay_evidence import read_packet
from learning_source_intake import enqueue_forward, stage_forward, stage_history
from services.storage_service import get_storage_service
from tools.learning_replay_import import verify_sources


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='phase', required=True)
    history = commands.add_parser('history')
    history.add_argument('packet', type=Path)
    history.add_argument('draft', type=Path)
    history.add_argument('sources', type=Path)
    forward = commands.add_parser('forward')
    forward.add_argument('session', type=Path)
    forward.add_argument('sources', type=Path)
    enqueue = commands.add_parser('enqueue-forward')
    enqueue.add_argument('session', type=Path)
    enqueue.add_argument('sources', type=Path)
    args = parser.parse_args()
    resource.setrlimit(resource.RLIMIT_AS, (1280 * 1024**2,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (120, 125))
    service = get_storage_service()
    now = datetime.now(timezone.utc)
    if args.phase == 'history':
        packet, _ = read_packet(args.packet)
        draft, _ = read_packet(args.draft)
        verify_sources(packet['sessions'], args.sources, production_intake=True)
        print(stage_history(service, packet, draft, now=now))
    else:
        row, _ = read_packet(args.session)
        queued = args.phase == 'enqueue-forward'
        reviewed = verify_sources([row], args.sources, supplemental=queued, production_intake=True)
        if queued:
            print(enqueue_forward(service, row, reviewed[row['session']], now=now))
        else:
            print(stage_forward(service, row, now=now))


if __name__ == '__main__':
    main()
