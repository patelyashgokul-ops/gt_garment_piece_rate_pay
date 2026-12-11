from datetime import timedelta
from uuid import uuid4
from odoo import fields
from odoo.exceptions import AccessError, ValidationError
from .quality_common import QualityCase


class TestQualityAcceptance(QualityCase):
    def test_Q01_complete_acceptance(self):
        e=self.production(); q=self.review(e,100)
        self.assertEqual(q.state,'confirmed');self.assertEqual(e.accepted_quantity,100)
        self.assertEqual(e.quality_state,'accepted');self.invariant(e)

    def test_Q02_complete_rejection(self):
        e=self.production();self.review(e,0,100)
        self.assertEqual(e.quality_state,'rejected');self.assertFalse(self.ledger(e));self.invariant(e)

    def test_Q03_mixed(self):
        e=self.production();self.review(e,80,20)
        self.assertEqual(e.quality_state,'mixed');self.invariant(e)

    def test_Q04_Q05_multiple_partial(self):
        e=self.production();self.review(e,40,10)
        self.assertEqual(e.pending_quality_quantity,50);self.assertEqual(e.quality_state,'partially_reviewed')
        self.review(e,45,5);self.assertEqual(e.accepted_quantity,85);self.invariant(e)

    def test_Q06_excess(self):
        e=self.production();self.review(e,90)
        with self.assertRaises(ValidationError):self.review(e,11)

    def test_Q07_Q12_quantity_inputs(self):
        e=self.production()
        for inspected,accepted,rejected,reason in [(1,-1,2,self.reason.id),(1,2,-1,False),(1.5,1,.5,self.reason.id),(0,0,0,False),(3,1,1,self.reason.id),(1,0,1,False)]:
            with self.subTest(inspected=inspected,accepted=accepted,rejected=rejected):
                with self.assertRaises(ValidationError):self.review(e,accepted,rejected,inspected_quantity=inspected,rejection_reason_id=reason)
        self.assertEqual(e.pending_quality_quantity,100)

    def test_Q13_void(self):
        e=self.production();e.action_void('Incorrect production')
        with self.assertRaises(ValidationError):self.review(e,1)

    def test_Q15_closed_bundle(self):
        e=self.production();e.bundle_id.action_close();self.review(e,100);self.invariant(e)

    def test_Q16_Q17_dates(self):
        e=self.production()
        for day in (e.work_date+timedelta(days=1),e.work_date-timedelta(days=1)):
            with self.assertRaises(ValidationError):self.review(e,1,inspection_date=day)

    def test_Q18_Q19_immutability(self):
        q=self.review(self.production(),100)
        for action in (lambda:q.write({'accepted_quantity':1}),q.unlink,q.copy):
            with self.assertRaises(AccessError):action()

    def test_Q20_drafts(self):
        e=self.production();draft=self.as_role('gt.gpr.quality.review','quality').create(dict(work_entry_id=e.id,inspected_quantity=100,accepted_quantity=100,rejected_quantity=0))
        self.assertEqual(e.pending_quality_quantity,100)
        self.review(e,100)
        with self.assertRaises(ValidationError):draft.action_confirm()

    def test_Q21_Q22_tokens(self):
        e=self.production();token=uuid4().hex;q=self.review(e,50,request_token=token)
        self.assertEqual(self.review(e,50,request_token=token),q)
        q.action_confirm();self.assertEqual(len(self.ledger(e)),1)
        with self.assertRaises(ValidationError):self.review(e,49,request_token=token)

    def test_Q25_forged_sources(self):
        e=self.production()
        for field,value in [('worker_id',self.worker.id),('company_id',self.company.id),('state','confirmed'),('confirmed_by',self.users['manager'].id)]:
            with self.assertRaises(AccessError):self.as_role('gt.gpr.quality.review','quality').create(dict(work_entry_id=e.id,inspected_quantity=1,accepted_quantity=1,rejected_quantity=0,**{field:value}))
