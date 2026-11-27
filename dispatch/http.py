from contextlib import closing

from closeout.close import close
from closeout.history import read_close
from closeout.report_store import ReportStore
from dispatch.delivery import submit_order
from dispatch.orders import OrderStore, issue
from dispatch.receipts import ReceiptStore
from dispatch.reconcile import confirm_evidence, lookup
from pad.http import DatabaseServer, JsonHandler, connect
from programme.cues import CueDraft, identifier, integer
from programme.freeze import freeze, read_release
from programme.revisions import RevisionStore
from proof.samples import ProofSheetStore, preview


def identifiers(values, field):
    if not isinstance(values, list):
        raise ValueError(f'{field} must be an array')
    return tuple(identifier(value, field) for value in values)


def order_result(order, receipt):
    return {
        'order_id': order.order_id, 'source': order.source.as_dict(), 'delivery': order.delivery(),
        'status': 'confirmed' if receipt is not None else 'pending',
        'receipt': receipt.as_dict() if receipt is not None else None,
    }


class OperatorHandler(JsonHandler):
    def do_POST(self):
        self.handle_json(self._post)

    def do_GET(self):
        self.handle_json(self._get)

    def _post(self):
        route = self.route
        if route not in ('/initialize', '/edit', '/preview', '/freeze', '/issue', '/close'):
            raise LookupError('operator route not found')
        body = self.body()
        with closing(connect(self.server.database)) as db:
            if route == '/issue':
                return self._issue(db, body)
            if route == '/close':
                return close(
                    OrderStore(db), ReceiptStore(db), ReportStore(db), self.server.device,
                    identifier(body['close_id'], 'close_id'), identifier(body['version'], 'version'),
                    identifiers(body['round_ids'], 'round_ids'),
                ).as_dict()
            return self._prepare(db, route, body)

    def _prepare(self, db, route, body):
        revisions = RevisionStore(db)
        profile = self.server.profile
        with db:
            db.execute('BEGIN IMMEDIATE')
            if route == '/initialize':
                snapshot, loaded = revisions.seed(self.server.seed_version, self.server.seed_cues)
                return {'initialized': loaded, 'draft': snapshot.as_dict()}
            version = identifier(body['version'], 'version')
            if route == '/edit':
                return revisions.edit(version, CueDraft.from_dict(body)).as_dict()
            proofs = ProofSheetStore(db)
            if route == '/preview':
                if identifier(body['profile_id'], 'profile_id') != profile.profile_id:
                    raise LookupError('device profile not found')
                return preview(
                    proofs, revisions.read_draft(version), identifier(body['round_id'], 'round_id'),
                    identifier(body['cue'], 'cue'), integer(body['beat_ms'], 'beat_ms', 1),
                    profile, identifier(body['proof_id'], 'proof_id'),
                ).as_dict()
            return freeze(
                db, revisions, proofs, profile, version, integer(body['revision'], 'revision', 1),
                identifiers(body['proof_ids'], 'proof_ids'),
            ).as_dict()

    def _issue(self, db, body):
        orders = OrderStore(db)
        receipts = ReceiptStore(db)
        device = self.server.device
        with db:
            db.execute('BEGIN IMMEDIATE')
            accepted = issue(
                orders, identifier(body['order_id'], 'order_id'), identifier(body['version'], 'version'),
                identifier(body['round_id'], 'round_id'), identifier(body['cue'], 'cue'),
            )
        receipt = lookup(orders, receipts, device, accepted.order_id)
        if receipt is None:
            accepted = orders.require(accepted.order_id)
            evidence = submit_order(orders, device, accepted)
            receipt = confirm_evidence(orders, receipts, accepted.order_id, evidence)
        return order_result(orders.require(accepted.order_id), receipt or receipts.read(accepted.order_id))

    def _get(self):
        with closing(connect(self.server.database)) as db:
            if self.route == '/draft':
                return RevisionStore(db).read_draft(self.query('version')).as_dict()
            if self.route == '/release':
                return read_release(db, self.query('version')).as_dict()
            if self.route == '/lookup':
                order_id = self.query('order_id')
                orders = OrderStore(db)
                receipt = lookup(orders, ReceiptStore(db), self.server.device, order_id)
                return order_result(orders.require(order_id), receipt)
            if self.route == '/read_close':
                return read_close(ReportStore(db), self.query('close_id')).as_dict()
            raise LookupError('operator route not found')


def make_operator_server(database, profile, device, seed_version, seed_cues, port=0):
    server = DatabaseServer(port, OperatorHandler, database)
    server.profile = profile
    server.device = device
    server.seed_version = seed_version
    server.seed_cues = seed_cues
    return server
