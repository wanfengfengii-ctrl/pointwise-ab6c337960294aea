import argparse
import json
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread

from closeout.report_store import ReportStore
from dispatch.delivery import DeliveryClient, DeviceUnavailable, request_json
from dispatch.http import make_operator_server
from dispatch.limited_delivery import LimitedPadClient
from dispatch.limited_orders import LimitedOrderStore
from dispatch.orders import OrderStore
from dispatch.receipts import ReceiptStore
from pad.http import PadControls, connect, make_pad_server
from pad.journal import EffectJournal
from pad.limited import LimitedSlotStore
from pad.slots import SlotStore
from programme.cues import CueDraft
from programme.freeze import initialize_releases
from programme.revisions import RevisionStore
from proof.profile import load_profile
from proof.samples import ProofSheetStore


SAMPLE_PATH = Path(__file__).resolve().parents[1] / 'samples' / 'shift.json'


class _UnusableDevice:
    """Placeholder client used while its service is intentionally offline."""

    def __getattr__(self, name):
        def fail(*args, **kwargs):
            raise DeviceUnavailable('device service is offline')

        return fail


def initialize_shift(operator_file, pad_file, profile):
    with closing(connect(operator_file)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        RevisionStore(db).initialize()
        ProofSheetStore(db).initialize()
        initialize_releases(db)
        OrderStore(db).initialize()
        ReceiptStore(db).initialize()
        ReportStore(db).initialize()
        LimitedOrderStore(db).initialize()
    with closing(connect(pad_file)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        journal = EffectJournal(db)
        journal.initialize()
        SlotStore(db, profile, journal).initialize()
        LimitedSlotStore(db).initialize()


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
            device = DeliveryClient(pad.base_url)
            limited_device = LimitedPadClient(pad.base_url)
            operator = make_operator_server(
                operator_file, profile, device, sample['version'],
                seed_cues, self.operator_port, limited_device=limited_device,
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

    def stop_pad(self):
        index = next(
            i for i, (server, _) in enumerate(self._threads) if server is self._pad_server()
        )
        server, thread = self._threads.pop(index)
        self._servers.remove(server)
        server.shutdown()
        thread.join()
        server.server_close()
        self.pad_url = None
        return server.database, self._pad_profile()

    def start_pad(self, database=None, profile=None, controls=None):
        sample = json.loads(SAMPLE_PATH.read_text(encoding='utf-8'))
        profile = profile or self._pad_profile() or load_profile(sample['profile'])
        pad_file = database or (self.data_dir / 'pad.sqlite3')
        pad = make_pad_server(pad_file, profile, controls or PadControls(), self.pad_port)
        self._servers.insert(0, pad)
        thread = Thread(target=pad.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        thread.start()
        self._threads.insert(0, (pad, thread))
        self.pad_url = pad.base_url
        operator = self._operator_server()
        if operator is not None:
            # Reconnect an operator that was started while the pad was down.
            operator.device = DeliveryClient(self.pad_url)
            operator.limited_device = LimitedPadClient(self.pad_url)
        return pad

    def _pad_server(self):
        for server, _ in self._threads:
            if type(server).__name__ == 'DatabaseServer' and hasattr(server, 'controls'):
                return server
        return None

    def _pad_profile(self):
        server = self._pad_server()
        return server.profile if server is not None else None

    def stop_operator(self):
        index = next(
            i for i, (server, _) in enumerate(self._threads) if server is self._operator_server()
        )
        server, thread = self._threads.pop(index)
        self._servers.remove(server)
        server.shutdown()
        thread.join()
        server.server_close()
        self.operator_url = None
        return server

    def start_operator(self, device=Ellipsis, limited_device=Ellipsis):
        sample = json.loads(SAMPLE_PATH.read_text(encoding='utf-8'))
        operator_file = self.data_dir / 'operator.sqlite3'
        seed_cues = tuple(CueDraft.from_dict(cue) for cue in sample['cues'])
        profile = self._pad_profile() or load_profile(sample['profile'])
        if device is Ellipsis:
            device = DeliveryClient(self.pad_url) if self.pad_url else _UnusableDevice()
        if limited_device is Ellipsis:
            limited_device = LimitedPadClient(self.pad_url) if self.pad_url else _UnusableDevice()
        operator = make_operator_server(
            operator_file, profile, device, sample['version'], seed_cues,
            self.operator_port, limited_device=limited_device,
        )
        self._servers.append(operator)
        thread = Thread(target=operator.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        thread.start()
        self._threads.append((operator, thread))
        self.operator_url = operator.base_url
        return operator

    def _operator_server(self):
        for server, _ in self._threads:
            if type(server).__name__ == 'DatabaseServer' and hasattr(server, 'limited_device'):
                return server
        return None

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


def _freeze_sample(operator, *, proof_prefix):
    draft = request_json(operator, '/initialize', {})['draft']
    version = draft['version']
    proof_ids = []
    for index, cue in enumerate(draft['cues'], 1):
        proof = request_json(operator, '/preview', {
            'version': version, 'round_id': cue['round_id'], 'cue': cue['cue'],
            'profile_id': 'mat-v1', 'proof_id': f'{proof_prefix}{index}', 'beat_ms': 100,
        })
        proof_ids.append(proof['proof_id'])
    request_json(operator, '/freeze', {
        'version': version, 'revision': draft['revision'], 'proof_ids': proof_ids,
    })
    return version


def _limited_demo(directory):
    shift = ShiftRuntime(directory)
    with shift:
        operator, pad = shift.operator_url, shift.pad_url
        version = _freeze_sample(operator, proof_prefix='P')
        limited_issue = lambda order_id, round_id, cue: request_json(operator, '/limited_issue', {
            'order_id': order_id, 'version': version, 'round_id': round_id, 'cue': cue,
        })

        # A registers and is held before its vibration; B vibrates but loses
        # its delivery reply.
        request_json(pad, '/controls', {'order_id': 'A', 'pause': True, 'drop_reply': False})
        a_pending = limited_issue('A', 'R1', 'A')
        request_json(pad, '/controls', {'order_id': 'B', 'pause': False, 'drop_reply': True})
        b_dropped = limited_issue('B', 'R2', 'B')
        if a_pending['status'] != 'pending' or b_dropped['status'] != 'pending':
            raise RuntimeError('A and B were expected to remain pending at the observation point')
        observation = request_json(pad, '/limited_slots')
        b_evidence = next(row['effect'] for row in observation['slots'] if row['order_id'] == 'B')
        if b_evidence['effect_seq'] != 1 or b_evidence['proof_id'] != 'P3':
            raise RuntimeError(f'unexpected parked B evidence: {b_evidence!r}')

        # C cannot take either full slot yet.
        if limited_issue('C', 'R1', 'A')['status'] != 'pending':
            raise RuntimeError('C was expected to wait while both slots were occupied')

        # Lookup verifies B without a new vibration and hands back B's slot.
        b_receipt = request_json(operator, '/limited_lookup', query={'order_id': 'B'})
        if b_receipt['status'] != 'confirmed' or b_receipt['receipt']['effect_seq'] != 1:
            raise RuntimeError(f'B lookup did not reclaim the original evidence: {b_receipt!r}')

        # C now occupies B's old slot; A remains pending in the other.
        c_receipt = limited_issue('C', 'R1', 'A')
        if c_receipt['receipt']['effect_seq'] != 2:
            raise RuntimeError(f'C should reuse B slot as effect 2: {c_receipt!r}')

        # Resume A via re-issue; the original frame is still valid.
        request_json(pad, '/controls', {'order_id': 'A', 'pause': False, 'drop_reply': False})
        a_receipt = limited_issue('A', 'R1', 'A')
        if a_receipt['receipt']['effect_seq'] != 3:
            raise RuntimeError(f'A should be the third retained vibration: {a_receipt!r}')

        order = [
            (name, request_json(operator, '/limited_lookup', query={'order_id': name})
             ['receipt']['effect_seq'])
            for name in ('B', 'C', 'A')
        ]
        if order != [('B', 1), ('C', 2), ('A', 3)]:
            raise RuntimeError(f'unexpected retained vibration order: {order!r}')
        if any(row['status'] != 'empty' for row in request_json(pad, '/limited_slots')['slots']):
            raise RuntimeError('handed-over evidence must not remain in the two pad slots')

        # Same order and parameters always return the identical first receipt.
        if limited_issue('B', 'R2', 'B') != b_receipt:
            raise RuntimeError('same-parameter reissue changed the B receipt')

    # Reopen both databases: confirmed receipts and the empty slots survive.
    with shift:
        reread = request_json(shift.operator_url, '/limited_lookup', query={'order_id': 'B'})
        if reread != b_receipt:
            raise RuntimeError(f'limited receipt changed after reopen: {reread!r}')
        slots = request_json(shift.pad_url, '/limited_slots')['slots']
        if [row['slot'] for row in slots] != [1, 2] or any(
                row['status'] != 'empty' for row in slots):
            raise RuntimeError(f'limited slots did not survive reopen: {slots!r}')

    print('POINTWISE_SCENARIO ' + json.dumps({
        'case_id': 'limited.two_slot_retained_evidence',
        'input': {'beat_ms': 100, 'issue_order': ['A', 'B', 'C'], 'pause': ['A'],
                  'drop_reply': ['B']},
        'expected': {'b_evidence': b_evidence, 'effect_order': [['B', 1], ['C', 2], ['A', 3]]},
        'actual': {'b_evidence': b_receipt['receipt'],
                   'effect_order': order},
        'code_paths': ['pad/limited.py', 'dispatch/limited_shift.py',
                       'dispatch/limited_orders.py', 'dispatch/limited_delivery.py'],
        'oracle': 'Two slots advance independently; B is verified by lookup without a new '
                  'vibration, C reuses the released slot, and the paused A keeps its frame '
                  'until re-issue gives the third sequence.',
    }, ensure_ascii=False))
    print(json.dumps({'B_receipt': b_receipt['receipt'], 'C_receipt': c_receipt['receipt'],
                      'A_receipt': a_receipt['receipt'], 'effect_order': order},
                     ensure_ascii=False, indent=2))


def _run_verification():
    import unittest

    loader = unittest.TestLoader()
    suite = loader.discover('tests', top_level_dir='.')
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    return 0 if result.wasSuccessful() and result.testsRun > 0 else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description='Science museum tactile demonstration service')
    modes = parser.add_subparsers(dest='mode', required=True)
    modes.add_parser('demo', help='run complete disposable demonstration shifts')
    modes.add_parser('verify', help='run the full unittest suite and report failures')
    serve = modes.add_parser('serve', help='open both loopback services using persistent databases')
    serve.add_argument('--data-dir', required=True)
    serve.add_argument('--operator-port', type=int, default=0)
    serve.add_argument('--pad-port', type=int, default=0)
    args = parser.parse_args(argv)
    if args.mode == 'verify':
        return _run_verification()
    if args.mode == 'demo':
        with TemporaryDirectory(prefix='tactile-demo-') as directory:
            _demo(directory)
        with TemporaryDirectory(prefix='tactile-limited-demo-') as directory:
            _limited_demo(directory)
        return
    with ShiftRuntime(args.data_dir, args.operator_port, args.pad_port) as shift:
        print(json.dumps({'operator': shift.operator_url, 'pad': shift.pad_url}), flush=True)
        try:
            Event().wait()
        except KeyboardInterrupt:
            return


if __name__ == '__main__':
    main()
