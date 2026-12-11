from uuid import uuid4
from .production_common import ProductionCase


class QualityCase(ProductionCase):
    def setUp(self):
        super().setUp()
        self.reason = self.as_role('gt.gpr.rejection.reason', 'manager').create(dict(name='Broken Seam', code='SEAM', company_id=self.company.id))

    def production(self, qty=100, rate=True, **rate_values):
        if rate:
            self.approved(date_end=False, **rate_values)
        return self.submit(self.bundle(opened=True, quantity=qty), qty).with_user(self.users['manager'])

    def review(self, entry, accepted, rejected=0, role='quality', **values):
        vals=dict(work_entry_id=entry.id, inspected_quantity=accepted+rejected, accepted_quantity=accepted,
                  rejected_quantity=rejected, request_token=uuid4().hex,
                  rejection_reason_id=self.reason.id if rejected else False)
        vals.update(values)
        return self.as_role('gt.gpr.quality.review',role).submit_review(**vals)

    def assignment(self, review, qty, worker=None, notes=''):
        return self.as_role('gt.gpr.rework','supervisor').create(dict(source_quality_review_id=review.id,
            requested_quantity=qty,rework_worker_id=(worker or self.worker).id,notes=notes))

    def inspect(self, rework, accepted, rejected):
        rework.action_complete()
        rework.with_user(self.users['quality']).action_inspect(accepted,rejected)

    def ledger(self, entry):
        return self.as_role('gt.gpr.earning.entry','manager').search([('work_entry_id','=',entry.id)],order='event_sequence')

    def invariant(self, entry):
        entry.invalidate_recordset()
        self.assertEqual(entry.completed_quantity,entry.accepted_quantity+entry.rejected_quantity+entry.pending_quality_quantity)
        self.assertLessEqual(entry.open_rework_quantity,entry.rejected_quantity)
        self.assertGreaterEqual(entry.available_rework_quantity,0)
        self.assertLessEqual(sum(self.ledger(entry).mapped('accepted_quantity')),entry.accepted_quantity)
