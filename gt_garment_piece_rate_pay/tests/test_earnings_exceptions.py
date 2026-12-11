from odoo.exceptions import AccessError,ValidationError
from .quality_common import QualityCase


class TestEarningsExceptions(QualityCase):
    def test_operational_dispute_preserves_evidence(self):
        e=self.production();q=self.review(e,100)
        x=q.action_report_dispute('Inspector reported a disputed acceptance decision')
        self.assertEqual(x.exception_category,'operational')
        self.assertEqual(x.quality_review_id,q)
        self.assertEqual(e.accepted_quantity,100)
        self.assertEqual(self.ledger(e).amount,250)
        self.assertEqual(len(self.as_role('gt.gpr.exception','quality').search([('work_entry_id','=',e.id)])),1)
        with self.assertRaises(ValidationError):x.with_user(self.users['manager']).action_resolve('Reviewed without correction reference')

    def test_X01_X02_deduplication(self):
        e=self.production(rate=False);self.review(e,40);self.review(e,60)
        self.assertEqual(len(e.exception_ids),1)
        self.assertFalse(self.ledger(e))
        self.assertFalse(e.action_resolve_rate('Attempted approved lookup'))
        self.assertTrue(all(x.state!='resolved' for x in e.exception_ids))

    def test_X04_X05_X12_review_activity(self):
        e=self.production(rate=False);x=e.exception_ids[0]
        x.action_start_review(self.users['payroll'].id);x.action_start_review(self.users['payroll'].id)
        self.assertEqual(x.state,'in_review');self.assertEqual(len(x.activity_ids),1)
        wizard=self.as_role('gt.gpr.exception.resolution.wizard','payroll').create(dict(company_id=self.company.id,mode='assign',exception_id=x.id,responsible_id=self.users['payroll'].id))
        wizard.action_resolve()
        self.assertEqual(x.responsible_id,self.users['payroll']);self.assertEqual(len(x.activity_ids),1)
        with self.assertRaises(ValidationError):x.action_start_review(self.users['operator'].id)

    def test_X06_X10_compensation(self):
        e=self.production();q=self.review(e,0,100)
        r=self.assignment(q,10,self.another_worker(),'Recovery specialist')
        x=self.as_role('gt.gpr.exception','manager').search([('rework_id','=',r.id)])
        with self.assertRaises(ValidationError):x.action_resolve('Reviewed')
        x.action_resolve('External compensation authorized and verified','EXT-2026-001')
        self.assertEqual(x.state,'resolved');self.assertEqual(x.resolved_by,self.users['manager'])
        self.assertEqual(x.resolution_reference,'EXT-2026-001')

    def test_X11_navigation(self):
        e=self.production(rate=False);x=e.exception_ids[0]
        self.assertEqual(x.action_open_source()['res_id'],e.id)
        with self.assertRaises(ValidationError):x.action_open_source('res.users')
