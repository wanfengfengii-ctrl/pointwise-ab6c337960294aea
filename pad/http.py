import json
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
from urllib.parse import parse_qs, urlsplit

from pad.execute import deliver
from pad.journal import EffectJournal
from pad.limited import LIMITED_SLOT_IDS, LimitedSlotStore, limited_slot_view
from pad.slots import PadRequest, SlotGrant, SlotStore
from pad.status import read_current_slot, read_effects, read_original_result
from programme.cues import Conflict, identifier, integer


def connect(database):
    db = sqlite3.connect(database, timeout=6, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    return db


class JsonHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # The operator and device have explicit, queryable business records.
        return

    def body(self):
        length = int(self.headers.get('Content-Length', '0'))
        if not 0 < length <= 1_048_576:
            raise ValueError('invalid JSON body length')
        payload = json.loads(self.rfile.read(length), parse_constant=self._invalid_constant)
        if not isinstance(payload, dict):
            raise ValueError('JSON body must be an object')
        return payload

    @staticmethod
    def _invalid_constant(token):
        raise ValueError(f'invalid JSON number: {token}')

    def query(self, name):
        values = parse_qs(urlsplit(self.path).query, keep_blank_values=True).get(name, ())
        if len(values) != 1:
            raise ValueError(f'one {name} query parameter is required')
        return identifier(values[0], name)

    @property
    def route(self):
        return urlsplit(self.path).path

    def send_payload(self, status, data):
        body = json.dumps(data, allow_nan=False).encode('utf-8')
        try:
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def handle_json(self, action):
        try:
            payload = action()
        except Conflict as error:
            self.send_payload(409, {'error': str(error)})
        except KeyError as error:
            self.send_payload(400, {'error': f'missing field {error.args[0]}'})
        except (ValueError, TypeError) as error:
            self.send_payload(400, {'error': str(error)})
        except LookupError as error:
            self.send_payload(404, {'error': str(error)})
        else:
            if payload is not None:
                self.send_payload(200, payload)


class DatabaseServer(ThreadingHTTPServer):
    def __init__(self, port, handler, database):
        super().__init__(('127.0.0.1', port), handler)
        self.database = database

    @property
    def base_url(self):
        return f'http://127.0.0.1:{self.server_port}'


class PadControls:
    def __init__(self):
        self._lock = Lock()
        self._paused = set()
        self._drop_replies = set()

    def configure(self, order_id, pause, drop_reply):
        if type(pause) is not bool or type(drop_reply) is not bool:
            raise ValueError('pause and drop_reply must be booleans')
        with self._lock:
            for selected, enabled in ((self._paused, pause), (self._drop_replies, drop_reply)):
                if enabled:
                    selected.add(order_id)
                else:
                    selected.discard(order_id)

    def is_paused(self, order_id):
        with self._lock:
            return order_id in self._paused

    def consume_drop(self, order_id):
        with self._lock:
            if order_id not in self._drop_replies:
                return False
            self._drop_replies.remove(order_id)
            return True


class PadHandler(JsonHandler):
    def do_POST(self):
        self.handle_json(self._post)

    def do_GET(self):
        self.handle_json(self._get)

    def _post(self):
        route = self.route
        if route not in (
            '/controls', '/reserve', '/deliver',
            '/limited_assign', '/limited_register', '/limited_deliver',
            '/limited_collect', '/limited_release',
        ):
            raise LookupError('pad route not found')
        body = self.body()
        controls = self.server.controls
        if route == '/controls':
            controls.configure(identifier(body['order_id'], 'order_id'), body['pause'], body['drop_reply'])
            return {'status': 'configured'}
        profile = self.server.profile
        with closing(connect(self.server.database)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            journal = EffectJournal(db)
            if route.startswith('/limited_'):
                return self._limited(route, body, profile, db, controls)
            slots = SlotStore(db, profile, journal)
            if route == '/reserve':
                grant = slots.reserve(PadRequest.from_dict(body, profile))
                return {
                    'status': 'reserved' if grant is not None else 'busy',
                    'grant': grant.as_dict() if grant is not None else None,
                }
            request = PadRequest.from_dict(body, profile)
            outcome = deliver(
                slots, journal, request, SlotGrant.from_dict(body),
                paused=controls.is_paused(request.order_id),
            )
        if outcome.outcome == 'executed' and controls.consume_drop(request.order_id):
            self.close_connection = True
            return None
        return outcome.as_dict()

    def _limited(self, route, body, profile, db, controls):
        limited = LimitedSlotStore(db)
        if route == '/limited_assign':
            assignment = limited.assign()
            if assignment is None:
                return {'status': 'busy', 'slot': None, 'generation': None}
            slot, generation = assignment
            return {'status': 'assigned', 'slot': slot, 'generation': generation}
        request = PadRequest.from_dict(body, profile)
        slot = integer(body['slot'], 'slot', 1)
        if slot not in LIMITED_SLOT_IDS:
            raise LookupError('slot is outside the retained-evidence pad')
        frame = identifier(body['frame'], 'frame')
        if route == '/limited_register':
            generation = integer(body['generation'], 'generation', 0)
            occupancy = limited.register(request, slot, generation, frame)
            return {
                'status': 'reserved' if occupancy is not None else 'busy',
                'slot': slot,
            }
        if route == '/limited_deliver':
            occupancy, outcome = limited.deliver(
                request, slot, frame, paused=controls.is_paused(request.order_id),
            )
            if outcome == 'invalid':
                return {'outcome': 'invalid', 'effect': None}
            if outcome == 'executed' and controls.consume_drop(request.order_id):
                self.close_connection = True
                return None
            return {'outcome': outcome, 'effect': occupancy.effect()}
        if route == '/limited_collect':
            try:
                occupancy = limited.collect(slot, frame)
            except LookupError:
                # A retired frame must produce a neutral empty answer rather
                # than occupying a slot or changing any现场 state.
                return {'effect': None}
            if occupancy.status != 'executed':
                return {'effect': None}
            return {'effect': occupancy.effect()}
        released = limited.release(slot, frame)
        return {'status': 'released' if released else 'unknown', 'slot': slot}

    def _get(self):
        with closing(connect(self.server.database)) as db, db:
            db.execute('BEGIN')
            journal = EffectJournal(db)
            if self.route == '/slot':
                slot = int(self.query('slot'))
                if slot not in self.server.profile.slot_cycle:
                    raise LookupError('short number not in device profile')
                return read_current_slot(SlotStore(db, self.server.profile, journal), journal, slot)
            if self.route == '/result':
                return read_original_result(journal, self.query('order_id'))
            if self.route == '/effects':
                return read_effects(journal)
            if self.route == '/limited_slots':
                limited = LimitedSlotStore(db)
                return {'slots': [limited_slot_view(item) for item in limited.snapshot()]}
            raise LookupError('pad route not found')


def make_pad_server(database, profile, controls, port=0):
    server = DatabaseServer(port, PadHandler, database)
    server.profile = profile
    server.controls = controls
    return server
