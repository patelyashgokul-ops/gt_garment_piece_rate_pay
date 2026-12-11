from .quality_common import QualityCase


class TestQualityReconciliation(QualityCase):
    def test_Q23_Q24_recovery_reconciliation(self):
        e=self.production();q=self.review(e,80,15)
        self.assertEqual((e.accepted_quantity,e.rejected_quantity,e.pending_quality_quantity),(80,15,5))
        r=self.assignment(q,10);self.inspect(r,10,0)
        self.assertEqual((e.accepted_quantity,e.rejected_quantity,e.pending_quality_quantity),(90,5,5))
        self.assertEqual(e.completed_quantity,100);self.invariant(e)

    def test_REG06_draft_void(self):
        e=self.production();draft=self.as_role('gt.gpr.quality.review','quality').create(dict(work_entry_id=e.id,inspected_quantity=100,accepted_quantity=100,rejected_quantity=0))
        e.action_void('Unused draft');self.assertEqual(draft.state,'cancelled')

    def test_business_scenario_500(self):
        e=self.production(qty=500,rate_amount=3)
        q=self.review(e,450,30);self.assertEqual(e.pending_quality_quantity,20)
        self.review(e,20);r=self.assignment(q,20);self.inspect(r,20,0)
        self.assertEqual((e.accepted_quantity,e.rejected_quantity,e.pending_quality_quantity),(490,10,0))
        self.assertEqual(sum(self.ledger(e).mapped('amount')),1470)
        self.invariant(e)
