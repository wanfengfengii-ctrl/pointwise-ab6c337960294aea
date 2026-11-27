import json
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
from urllib.parse import parse_qs, urlsplit

from pad.execute import deliver
from pad.journal import EffectJournal
from pad.slots import PadRequest, SlotGrant, SlotStore
from pad.status import read_current_slot, read_effects, read_original_result
from programme.cues import Conflict, identifier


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
        if route not in ('/controls', '/reserve', '/deliver'):
            raise LookupError('pad route not found')
        body = self.body()
        controls = self.server.controls
        if route == '/controls':
            controls.configure(identifier(body['order_id'], 'order_id'), body['pause'], body['drop_reply'])
            return {'status': 'configured'}
        profile = self.server.profile
        request = PadRequest.from_dict(body, profile)
        with closing(connect(self.server.database)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            journal = EffectJournal(db)
            slots = SlotStore(db, profile, journal)
            if route == '/reserve':
                grant = slots.reserve(request)
                return {
                    'status': 'reserved' if grant is not None else 'busy',
                    'grant': grant.as_dict() if grant is not None else None,
                }
            outcome = deliver(
                slots, journal, request, SlotGrant.from_dict(body),
                paused=controls.is_paused(request.order_id),
            )
        if outcome.outcome == 'executed' and controls.consume_drop(request.order_id):
            self.close_connection = True
            return None
        return outcome.as_dict()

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
            raise LookupError('pad route not found')


def make_pad_server(database, profile, controls, port=0):
    server = DatabaseServer(port, PadHandler, database)
    server.profile = profile
    server.controls = controls
    return server
