from odoo.tools.float_utils import float_round
from .quality_common import QualityCase


class TestEarningsRounding(QualityCase):
    def test_currency_increment_has_no_binary_tail_in_ledger(self):
        self.company.currency_id.rounding=.05
        e=self.production(qty=3,rate_amount=.05)
        for _attempt in range(3):self.review(e,1)
        self.env.flush_all()
        self.env.cr.execute('SELECT sum(amount)::text FROM gt_gpr_earning_entry WHERE work_entry_id=%s',[e.id])
        from decimal import Decimal
        self.assertEqual(Decimal(self.env.cr.fetchone()[0]),Decimal('.15'))
        self.assertEqual(self.ledger(e).mapped('amount'),[.05,.05,.05])

    def test_E30_live_rounding_cannot_reround_historical_credit(self):
        e=self.production(qty=10,rate_amount=.027)
        self.review(e,1)
        self.company.currency_id.rounding=.05
        for _ in range(9):self.review(e,1)
        self.env.flush_all();self.ledger(e).invalidate_recordset()
        self.assertAlmostEqual(sum(self.ledger(e).mapped('amount')),.27)
        self.assertAlmostEqual(e.calculated_earnings,.27)
        self.assertEqual(e.rate_snapshot_ids.currency_rounding_snapshot,.01)

    def test_E26_E27_split_equals_single(self):
        e=self.production(qty=100,rate_amount=.333333,rate_basis_qty=100)
        for qty in (1,1,3,5,10,30,50):self.review(e,qty)
        ledger=self.ledger(e)
        self.assertEqual(sum(ledger.mapped('accepted_quantity')),100)
        self.assertAlmostEqual(sum(ledger.mapped('amount')),.33)
        self.assertEqual(ledger[0].amount,0)
        self.assertEqual(ledger.mapped('event_sequence'),list(range(1,8)))
        self.assertAlmostEqual(sum(ledger.mapped('unrounded_amount')),.333333,places=6)
        single=self.production(qty=100,rate=False)
        self.review(single,100)
        self.assertAlmostEqual(sum(ledger.mapped('amount')),self.ledger(single).amount)

    def test_E28_E30_historical_rounding(self):
        self.company.currency_id.rounding=.05
        e=self.production(qty=10,rate_amount=.027)
        self.review(e,1)
        self.company.currency_id.rounding=.01
        for _ in range(9):self.review(e,1)
        self.assertEqual(e.rate_snapshot_ids.currency_rounding_snapshot,.05)
        self.assertAlmostEqual(sum(self.ledger(e).mapped('amount')),float_round(.27,precision_rounding=.05))

    def test_E29_deferred_order(self):
        e=self.production(qty=10,rate=False)
        a=self.review(e,1);b=self.review(e,2);c=self.review(e,7)
        self.approved(date_end=False,rate_amount=.333333,rate_basis_qty=10)
        e.action_resolve_rate('Historical evidence A')
        self.assertEqual(self.ledger(e).mapped('source_quality_review_id').ids,[a.id,b.id,c.id])
        self.assertAlmostEqual(sum(self.ledger(e).mapped('amount')),.33)
