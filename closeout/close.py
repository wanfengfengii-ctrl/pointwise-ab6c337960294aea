from dataclasses import dataclass

from closeout.collect import collect_rounds
from closeout.reconcile import reconcile_rounds
from closeout.report_store import SessionReport
from programme.cues import Conflict
from programme.freeze import read_release


@dataclass(frozen=True)
class CloseOutcome:
    close_id: str
    report: SessionReport | None
    pending_orders: tuple[str, ...] = ()
    issues: tuple[str, ...] = ()

    def as_dict(self):
        if self.report is not None:
            return self.report.as_dict()
        return {
            'status': 'pending', 'close_id': self.close_id, 'rows': None,
            'pending_orders': list(self.pending_orders), 'issues': list(self.issues),
        }


def close(orders, receipts, reports, device, close_id, version, round_ids):
    scope = tuple(sorted(set(round_ids)))
    if not scope:
        raise ValueError('close needs at least one round')
    with orders.db:
        orders.db.execute('BEGIN IMMEDIATE')
        signed = reports.read_signed(close_id)
        if signed is not None:
            if (signed.version, signed.round_ids) != (version, scope):
                raise Conflict('close_id already refers to another scope')
            return CloseOutcome(close_id, signed)
        allowed = set(read_release(orders.db, version).round_ids)
        if not set(scope) <= allowed:
            raise LookupError('round not found in frozen version')
        inputs = collect_rounds(orders, receipts, device, version, scope)
        result = reconcile_rounds(inputs)
        if not result.ready:
            return CloseOutcome(close_id, None, result.pending_orders, result.issues)
        report = SessionReport(close_id, version, scope, result.lines)
        reports.save_signed(report)
        return CloseOutcome(close_id, report)
