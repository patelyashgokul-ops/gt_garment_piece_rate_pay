from .quality_common import QualityCase
from datetime import timedelta
from odoo import fields
from odoo.exceptions import AccessError,ValidationError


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
        inr=self.env.ref('base.INR');inr.active=True;self.company.currency_id=inr
        self.product.name="Men's Formal Shirt";self.employee.name='Worker A'
        e=self.production(qty=500,rate_amount=3)
        self.assertEqual(e.pending_quality_quantity,500)
        q=self.review(e,450,30)
        self.assertEqual((e.accepted_quantity,e.rejected_quantity,e.pending_quality_quantity),(450,30,20))
        self.assertEqual(sum(self.ledger(e).mapped('amount')),1350)
        r=self.assignment(q,30);self.inspect(r,25,5)
        self.assertEqual((e.accepted_quantity,e.rejected_quantity,e.pending_quality_quantity),(475,5,20))
        self.assertEqual(sum(self.ledger(e).mapped('amount')),1425)
        self.review(e,20)
        self.assertEqual((e.accepted_quantity,e.rejected_quantity,e.pending_quality_quantity),(495,5,0))
        self.assertEqual(sum(self.ledger(e).mapped('amount')),1485)
        final=self.assignment(q,5);self.inspect(final,5,0)
        self.assertEqual((e.accepted_quantity,e.rejected_quantity,e.pending_quality_quantity),(500,0,0))
        final.with_user(self.users['quality']).action_inspect(5,0);q.action_confirm()
        self.assertEqual(sum(self.ledger(e).mapped('amount')),1500)
        self.assertEqual(self.ledger(e).currency_id,inr)
        rate=e.rate_snapshot_ids.rate_id
        rate.write(dict(retirement_date=e.work_date,retirement_request_reason='Future rate revision'))
        rate.action_retire()
        self.approved(date_start=e.work_date+timedelta(days=1),date_end=False,rate_amount=4)
        self.assertEqual(sum(self.ledger(e).mapped('amount')),1500)
        with self.assertRaises(ValidationError):e.action_void('Unsafe void attempt')
        for role in ('operator','quality'):
            with self.assertRaises(AccessError):self.ledger(e).with_user(self.users[role]).read(['amount'])
        payroll=self.ledger(e).with_user(self.users['payroll'])
        self.assertEqual(sum(row['amount'] for row in payroll.read(['amount'])),1500)
        with self.assertRaises(AccessError):payroll.write({'amount':0})
        with self.assertRaises(AccessError):self.ledger(e).with_user(self.other_manager).with_context(allowed_company_ids=self.other_company.ids).read(['amount'])
        self.invariant(e)

    def test_missing_rate_scenario_200(self):
        inr=self.env.ref('base.INR');inr.active=True;self.company.currency_id=inr
        e=self.production(qty=200,rate=False);self.review(e,180)
        self.assertEqual(e.accepted_quantity,180);self.assertFalse(self.ledger(e))
        self.assertEqual(e.earnings_state,'unresolved')
        self.approved(date_end=False,rate_amount=2.5)
        e.action_resolve_rate('Signed historical INR agreement confirmed','INR-200')
        e.action_resolve_rate('Idempotent authorized retry','INR-200')
        self.assertEqual(len(e.rate_snapshot_ids),1);self.assertEqual(len(self.ledger(e)),1)
        self.assertEqual(self.ledger(e).accepted_quantity,180);self.assertEqual(self.ledger(e).amount,450)
        self.assertEqual(self.ledger(e).currency_id,inr);self.invariant(e)
