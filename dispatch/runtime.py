import argparse
import json
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread

from closeout.report_store import ReportStore
from dispatch.delivery import DeliveryClient, request_json
from dispatch.http import make_operator_server
from dispatch.orders import OrderStore
from dispatch.receipts import ReceiptStore
from pad.http import PadControls, connect, make_pad_server
from pad.journal import EffectJournal
from pad.slots import SlotStore
from programme.cues import CueDraft
from programme.freeze import initialize_releases
from programme.revisions import RevisionStore
from proof.profile import load_profile
from proof.samples import ProofSheetStore


SAMPLE_PATH = Path(__file__).resolve().parents[1] / 'samples' / 'shift.json'


def initialize_shift(operator_file, pad_file, profile):
    with closing(connect(operator_file)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        RevisionStore(db).initialize()
        ProofSheetStore(db).initialize()
        initialize_releases(db)
        OrderStore(db).initialize()
        ReceiptStore(db).initialize()
        ReportStore(db).initialize()
    with closing(connect(pad_file)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        journal = EffectJournal(db)
        journal.initialize()
        SlotStore(db, profile, journal).initialize()


class ShiftRuntime:
    def __init__(self, data_dir, operator_port=0, pad_port=0):
        self.data_dir = Path(data_dir)
        self.operator_port = operator_port
        self.pad_port = pad_port
        self._servers = []
        self._threads = []
        self.operator_url = None
        self.pad_url = None

    def start(self):
        if self._servers:
            raise RuntimeError('shift is already running')
        sample = json.loads(SAMPLE_PATH.read_text(encoding='utf-8'))
        profile = load_profile(sample['profile'])
        seed_cues = tuple(CueDraft.from_dict(cue) for cue in sample['cues'])
        self.data_dir.mkdir(parents=True, exist_ok=True)
        operator_file = self.data_dir / 'operator.sqlite3'
        pad_file = self.data_dir / 'pad.sqlite3'
        initialize_shift(operator_file, pad_file, profile)
        try:
            pad = make_pad_server(pad_file, profile, PadControls(), self.pad_port)
            self._servers.append(pad)
            operator = make_operator_server(
                operator_file, profile, DeliveryClient(pad.base_url), sample['version'],
                seed_cues, self.operator_port,
            )
            self._servers.append(operator)
            for server in self._servers:
                thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
                thread.start()
                self._threads.append((server, thread))
        except BaseException:
            self.stop()
            raise
        self.pad_url = pad.base_url
        self.operator_url = operator.base_url
        return self

    def stop(self):
        for server, thread in reversed(self._threads):
            server.shutdown()
            thread.join()
        for server in reversed(self._servers):
            server.server_close()
        self._threads.clear()
        self._servers.clear()
        self.operator_url = None
        self.pad_url = None

    def __enter__(self):
        return self.start()

    def __exit__(self, exc_type, exc, traceback):
        self.stop()


def _demo(directory):
    shift = ShiftRuntime(directory)
    with shift:
        operator = shift.operator_url
        draft = request_json(operator, '/initialize', {})['draft']
        version = draft['version']
        proof_ids = []
        for index, cue in enumerate(draft['cues'], 1):
            proof = request_json(operator, '/preview', {
                'version': version, 'round_id': cue['round_id'], 'cue': cue['cue'],
                'profile_id': 'mat-v1', 'proof_id': f'D{index}', 'beat_ms': 100,
            })
            proof_ids.append(proof['proof_id'])
        release = request_json(operator, '/freeze', {
            'version': version, 'revision': draft['revision'], 'proof_ids': proof_ids,
        })
        light_patterns = [cue['pattern'] for cue in release['cues'] if cue['cue'] in ('A', 'B')]
        expected_patterns = [[[0, 200, 2]], [[0, 200, 2]]]
        if light_patterns != expected_patterns:
            raise RuntimeError(f'unexpected frozen patterns: {light_patterns!r}')
        for order_id, round_id, cue in (('Z01', 'R1', 'A'), ('A01', 'R2', 'B')):
            reply = request_json(operator, '/issue', {
                'order_id': order_id, 'version': version, 'round_id': round_id, 'cue': cue,
            })
            if reply['status'] != 'confirmed':
                raise RuntimeError(f'order was not confirmed: {order_id}')
        effects = DeliveryClient(shift.pad_url).read_effects()
        actual = [[row['order_id'], row['effect_seq'], row['pattern']] for row in effects]
        expected = [['Z01', 1, [[0, 200, 2]]], ['A01', 2, [[0, 200, 2]]]]
        if actual != expected:
            raise RuntimeError(f'unexpected ordered effects: {actual!r}')
        signed = request_json(operator, '/close', {
            'close_id': 'C1', 'version': version, 'round_ids': ['R2', 'R1'],
        })
        if signed['status'] != 'signed':
            raise RuntimeError(f'closeout was not signed: {signed!r}')
    with shift:
        reread = request_json(shift.operator_url, '/read_close', query={'close_id': 'C1'})
        rows = [[row['order_id'], row['effect_seq'], row['pattern']] for row in reread['rows']]
        if reread != signed or rows != expected:
            raise RuntimeError(f'unexpected closeout after reopen: {reread!r}')
    print('POINTWISE_SCENARIO ' + json.dumps({
        'case_id': 'v8.actual_order',
        'input': {'beat_ms': 100, 'rounds': ['R1', 'R2'], 'issue_order': ['Z01', 'A01']},
        'expected': expected, 'actual': actual, 'downstream_expected': expected,
        'downstream_actual': rows,
        'code_paths': ['proof/render.py', 'pad/journal.py', 'closeout/reconcile.py', 'closeout/history.py'],
        'oracle': 'Two adjacent 100 ms beats at strength 2 form 200 ms. With an empty pad, explicit issue order gives sequences 1 and 2.',
    }, ensure_ascii=False))
    print(json.dumps(reread, ensure_ascii=False, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(description='Science museum tactile demonstration service')
    modes = parser.add_subparsers(dest='mode', required=True)
    modes.add_parser('demo', help='run a complete disposable demonstration shift')
    serve = modes.add_parser('serve', help='open both loopback services using persistent databases')
    serve.add_argument('--data-dir', required=True)
    serve.add_argument('--operator-port', type=int, default=0)
    serve.add_argument('--pad-port', type=int, default=0)
    args = parser.parse_args(argv)
    if args.mode == 'demo':
        with TemporaryDirectory(prefix='tactile-demo-') as directory:
            _demo(directory)
        return
    with ShiftRuntime(args.data_dir, args.operator_port, args.pad_port) as shift:
        print(json.dumps({'operator': shift.operator_url, 'pad': shift.pad_url}), flush=True)
        try:
            Event().wait()
        except KeyboardInterrupt:
            return


if __name__ == '__main__':
    main()
