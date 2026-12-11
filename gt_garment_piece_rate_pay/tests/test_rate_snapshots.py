from odoo.exceptions import AccessError
from .quality_common import QualityCase


class TestRateSnapshots(QualityCase):
    def test_S01_S10_snapshot(self):
        e=self.production(rate_amount=.123456,rate_basis_qty=10)
        s=e.rate_snapshot_ids
        self.assertEqual(s.rate_amount_snapshot,.123456)
        self.assertEqual(s.work_date,e.work_date)
        self.assertEqual(s.resolution_method,'production_recording')
        self.assertEqual(s.resolved_by,self.users['operator'])
        for action in (lambda:s.write({'rate_amount_snapshot':999}),s.unlink,s.copy,lambda:self.env['gt.gpr.rate.snapshot'].create({})):
            with self.assertRaises(AccessError):action()

    def test_S02_S04_precedence(self):
        default=self.approved(date_end=False,rate_amount=1)
        self.approved(date_end=False,rate_amount=2,product_id=self.product.id)
        specific=self.approved(date_end=False,rate_amount=3,worker_id=self.worker.id)
        e=self.production(rate=False)
        self.assertEqual(e.rate_snapshot_ids.rate_id,specific)

    def test_S12_S14_deferred(self):
        e=self.production(rate=False);self.assertFalse(e.rate_snapshot_ids)
        self.review(e,80,20);self.assertFalse(self.ledger(e))
        self.assertEqual(e.earnings_state,'unresolved')
        self.approved(date_end=False)
        self.assertTrue(e.action_resolve_rate('Signed historical agreement verified','AG-2026'))
        self.assertEqual(e.rate_snapshot_ids.resolution_method,'historical_resolution')
        self.assertEqual(sum(self.ledger(e).mapped('amount')),200)
        self.assertEqual(e.earnings_state,'resolved')
        e.action_resolve_rate('Retry same authorized resolution')
        self.assertEqual(len(self.ledger(e)),1)
        self.assertTrue(all(x.state=='resolved' for x in e.exception_ids))

    def test_S15_phase2_historical(self):
        e=self.production();s=e.rate_snapshot_ids
        # Simulate pre-Phase-3 evidence in the isolated fixture only.
        self.env.cr.execute('DELETE FROM gt_gpr_rate_snapshot WHERE id=%s',[s.id]);self.env.invalidate_all()
        self.review(e,100)
        self.assertFalse(self.ledger(e))
        e.action_resolve_rate('Controlled Phase 2 historical backfill')
        self.assertEqual(e.rate_snapshot_ids.resolution_method,'historical_resolution')
        self.assertEqual(sum(self.ledger(e).mapped('accepted_quantity')),100)
