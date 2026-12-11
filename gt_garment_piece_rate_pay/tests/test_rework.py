from odoo.exceptions import AccessError,ValidationError
from .quality_common import QualityCase


class TestRework(QualityCase):
    def test_R03_R04_non_rejected_lineage(self):
        e=self.production();q=self.review(e,40)
        with self.assertRaises(ValidationError):self.assignment(q,1)

    def test_R21_R23_assignment_authorization(self):
        e=self.production();q=self.review(e,80,20)
        values=dict(source_quality_review_id=q.id,rework_worker_id=self.worker.id,requested_quantity=5)
        for role in ('operator','quality','payroll'):
            with self.assertRaises(AccessError):self.as_role('gt.gpr.rework',role).create(values)
        foreign=self.env['gt.gpr.worker'].create(dict(employee_id=self.other_employee.id,company_id=self.other_company.id))
        with self.assertRaises((AccessError,ValidationError)):self.assignment(q,5,worker=foreign)
        with self.assertRaises(AccessError):self.as_role('gt.gpr.rework','manager').create(dict(values,work_entry_id=e.id))
    def test_R01_R17_repeated_recovery_lineage(self):
        e=self.production();q=self.review(e,80,20)
        r=self.assignment(q,15)
        self.assertEqual(e.available_rework_quantity,5)
        self.inspect(r,12,3)
        self.assertEqual((e.accepted_quantity,e.rejected_quantity),(92,8))
        r2=self.assignment(q,8);self.inspect(r2,0,8)
        r3=self.assignment(q,8);self.inspect(r3,8,0)
        self.assertEqual(e.accepted_quantity,100)
        self.assertEqual(sum(e.rework_ids.mapped('requested_quantity')),31)
        self.assertEqual(e.recovered_accepted_quantity,20)
        self.assertEqual(e.bundle_operation_id.completed_quantity,100)
        self.assertEqual(sum(self.ledger(e).mapped('accepted_quantity')),100)
        self.assertEqual(self.ledger(e).worker_id,self.worker)
        recovery_sources=self.ledger(e).filtered(lambda item:item.source_type=='rework_recovery').source_rework_id
        self.assertEqual(set(recovery_sources.ids),{r.id,r3.id})
        self.invariant(e)
        with self.assertRaises(ValidationError):self.assignment(q,1)

    def test_R03_R08_allocation(self):
        e=self.production();q=self.review(e,80,10)
        with self.assertRaises(ValidationError):self.assignment(q,11)
        a=self.assignment(q,5);b=self.assignment(q,5)
        self.assertEqual(e.available_rework_quantity,0)
        with self.assertRaises(ValidationError):self.assignment(q,1)
        a.action_cancel('Unused');self.assertEqual(e.available_rework_quantity,5)
        self.assignment(q,5);self.invariant(e)

    def test_R18_R19_cross_worker(self):
        e=self.production();q=self.review(e,80,20);other=self.another_worker()
        with self.assertRaises(ValidationError):self.assignment(q,5,worker=other)
        r=self.assignment(q,5,worker=other,notes='Specialist seam recovery')
        self.assertTrue(r.compensation_review_required)
        self.assertEqual(r.original_worker_id,self.worker)
        x=self.env['gt.gpr.exception'].search([('rework_id','=',r.id)])
        self.assertEqual(x.exception_type,'cross_worker_rework_compensation')
        self.inspect(r,5,0);self.assertEqual(self.ledger(e).worker_id,self.worker)

    def test_R20_R22_security_idempotency(self):
        e=self.production();q=self.review(e,80,20);r=self.assignment(q,10)
        with self.assertRaises(AccessError):r.with_user(self.users['operator']).action_complete()
        r.action_complete()
        with self.assertRaises(AccessError):r.action_inspect(10,0)
        inspector=r.with_user(self.users['quality']);inspector.action_inspect(10,0);inspector.action_inspect(10,0)
        self.assertEqual(len(self.ledger(e)),2)
        with self.assertRaises(ValidationError):inspector.action_inspect(9,1)
        with self.assertRaises(AccessError):r.write({'state':'assigned'})
        with self.assertRaises(ValidationError):e.action_void('Disputed')
