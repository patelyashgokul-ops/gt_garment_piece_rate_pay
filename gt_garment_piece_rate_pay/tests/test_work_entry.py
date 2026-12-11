from uuid import uuid4
from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from .production_common import ProductionCase


class TestWorkEntry(ProductionCase):
    def test_P01_submission(self):
        b = self.bundle(opened=True)
        e = self.submit(b)
        self.assertEqual(e.state,'recorded')
        self.assertEqual(e.recorded_by,self.users['operator'])
        self.assertTrue(e.recorded_at)
        self.assertEqual(e.work_date,fields.Date.context_today(e))

    def test_P02_partial(self):
        b = self.bundle(opened=True)
        self.submit(b,40)
        self.assertEqual(b.operation_ids.remaining_quantity,60)
        self.assertEqual(b.operation_ids.state,'in_progress')

    def test_P03_multiple_workers(self):
        b = self.bundle(opened=True)
        self.submit(b,40)
        self.submit(b,35,worker=self.another_worker())
        self.assertEqual(b.operation_ids.worker_count,2)
        self.assertEqual(b.operation_ids.remaining_quantity,25)

    def test_P04_repeated_partial(self):
        b = self.bundle(opened=True)
        self.submit(b,10)
        self.submit(b,10)
        self.assertEqual(b.operation_ids.completed_quantity,20)
        self.assertEqual(len(b.work_entry_ids),2)

    def test_P05_exact(self):
        b = self.bundle(opened=True)
        self.submit(b,100)
        self.assertEqual(b.operation_ids.remaining_quantity,0)
        self.assertEqual(b.operation_ids.state,'completed')

    def test_P06_excess(self):
        b = self.bundle(opened=True)
        self.submit(b,99)
        with self.assertRaises(ValidationError): self.submit(b,2)
        self.assertEqual(b.operation_ids.completed_quantity,99)

    def test_P07_zero(self):
        with self.assertRaises(ValidationError): self.submit(self.bundle(opened=True),0)

    def test_P08_negative(self):
        with self.assertRaises(ValidationError): self.submit(self.bundle(opened=True),-1)

    def test_P09_fractional(self):
        with self.assertRaises(ValidationError): self.submit(self.bundle(opened=True),1.5)

    def test_P10_draft(self):
        with self.assertRaises(ValidationError): self.submit(self.bundle())

    def test_P11_closed(self):
        b = self.bundle(opened=True)
        self.submit(b,100)
        b.action_close()
        with self.assertRaises(ValidationError): self.submit(b,1)

    def test_P12_cancelled(self):
        b = self.bundle()
        b.cancellation_reason = 'Withdrawn'
        b.action_cancel()
        with self.assertRaises(ValidationError): self.submit(b)

    def test_P13_invalid_operation_link(self):
        b = self.bundle(opened=True)
        w = self.station(b)
        w.action_validate()
        w.bundle_operation_id = self.bundle(opened=True).operation_ids
        with self.assertRaises(ValidationError): w.action_submit()

    def test_P14_operation_progress(self):
        b = self.bundle(opened=True)
        self.submit(b,40)
        self.assertEqual(b.operation_ids.completion_percentage,40)

    def test_P15_bundle_progress(self):
        b = self.bundle(opened=True)
        self.submit(b,40)
        self.assertEqual(b.production_progress,40)
        self.assertEqual(b.remaining_operation_count,1)

    def test_P16_operation_pieces(self):
        for i in range(3):
            op = self.env['gt.gpr.operation'].create({'company_id':self.company.id,'name':f'Op {i}','code':f'OP{i}'})
            self.env['gt.gpr.style.operation'].create({'company_id':self.company.id,'product_id':self.product.id,'operation_id':op.id})
        b = self.bundle(opened=True)
        self.assertEqual(b.quantity,100)
        self.assertEqual(b.total_operation_capacity,400)
        self.submit(b,40)
        self.assertEqual(b.production_progress,10)

    def test_P17_worker_aggregation(self):
        b = self.bundle(opened=True)
        self.submit(b,40)
        self.submit(b,35)
        grouped = self.as_role('gt.gpr.work.entry','operator')._read_group([('bundle_id','=',b.id),('state','=','recorded')],['worker_id'],['completed_quantity:sum'])
        self.assertEqual(grouped[0][1],75)

    def test_P18_immutability(self):
        e = self.submit(self.bundle(opened=True))
        with self.assertRaises(AccessError): e.write({'completed_quantity':1})

    def test_P19_delete(self):
        with self.assertRaises(AccessError): self.submit(self.bundle(opened=True)).unlink()

    def test_P20_snapshots(self):
        e = self.submit(self.bundle(opened=True))
        self.operation.name = 'Changed'
        self.employee.name = 'Changed employee'
        self.assertEqual(e.operation_name_snapshot,'Collar Stitching')
        self.assertEqual(e.worker_name_snapshot,'Production Worker A')

    def test_D01_idempotent(self):
        b = self.bundle(opened=True)
        token = uuid4().hex
        e = self.submit(b,token=token)
        self.assertEqual(self.submit(b,token=token),e)
        self.assertEqual(len(b.work_entry_ids),1)

    def test_D02_conflict(self):
        b = self.bundle(opened=True)
        token = uuid4().hex
        self.submit(b,token=token)
        with self.assertRaises(ValidationError): self.submit(b,qty=11,token=token)

    def test_D03_distinct_tokens(self):
        b = self.bundle(opened=True)
        self.assertNotEqual(self.submit(b),self.submit(b))

    def test_D04_void_retry(self):
        b = self.bundle(opened=True)
        token = uuid4().hex
        e = self.submit(b,token=token)
        e.with_user(self.users['supervisor']).action_void('Mistake')
        self.assertEqual(self.submit(b,token=token).state,'void')
        self.assertEqual(b.operation_ids.remaining_quantity,100)

    def test_D05_other_actor(self):
        b = self.bundle(opened=True)
        token = uuid4().hex
        self.submit(b,token=token)
        with self.assertRaises(AccessError): self.submit(b,role='supervisor',token=token)

    def test_V01_authorized_void(self):
        e = self.submit(self.bundle(opened=True))
        e.with_user(self.users['supervisor']).action_void('Incorrect scan')
        self.assertEqual(e.state,'void')
        self.assertEqual(e.voided_by,self.users['supervisor'])
        self.assertTrue(e.voided_at)

    def test_V02_unauthorized_void(self):
        with self.assertRaises(AccessError): self.submit(self.bundle(opened=True)).action_void('Attempt')

    def test_V03_missing_reason(self):
        e = self.submit(self.bundle(opened=True)).with_user(self.users['supervisor'])
        with self.assertRaises(ValidationError): e.action_void('  ')

    def test_V04_capacity_release(self):
        b = self.bundle(opened=True)
        self.submit(b,40).with_user(self.users['supervisor']).action_void('Correction')
        self.assertEqual(b.operation_ids.remaining_quantity,100)
        self.assertEqual(b.operation_ids.state,'pending')

    def test_V05_progress_release(self):
        b = self.bundle(opened=True)
        self.submit(b,40).with_user(self.users['supervisor']).action_void('Correction')
        self.assertEqual(b.production_progress,0)

    def test_V06_repeat(self):
        e = self.submit(self.bundle(opened=True)).with_user(self.users['supervisor'])
        e.action_void('Correction')
        with self.assertRaises(UserError): e.action_void('Again')

    def test_V07_history(self):
        e = self.submit(self.bundle(opened=True)).with_user(self.users['supervisor'])
        original = e.read(['completed_quantity','worker_id','operation_id','request_token','recorded_by'])[0]
        e.action_void('Correction')
        self.assertEqual(e.read(list(original.keys()))[0],original)

    def test_V08_delete_void(self):
        e = self.submit(self.bundle(opened=True)).with_user(self.users['supervisor'])
        e.action_void('Correction')
        with self.assertRaises(AccessError): e.unlink()

    def test_V09_restore(self):
        e = self.submit(self.bundle(opened=True)).with_user(self.users['supervisor'])
        e.action_void('Correction')
        with self.assertRaises(AccessError): e.write({'state':'recorded'})

    def test_V10_closed(self):
        b = self.bundle(opened=True)
        e = self.submit(b,100).with_user(self.users['supervisor'])
        b.action_close()
        with self.assertRaises(UserError): e.action_void('Correction')

    def test_C06_atomic_rejection(self):
        b = self.bundle(opened=True)
        token = uuid4().hex
        with self.assertRaises(ValidationError), self.cr.savepoint(): self.submit(b,101,token=token)
        self.assertFalse(b.work_entry_ids)
        self.assertEqual(b.operation_ids.completed_quantity,0)
        self.assertFalse(self.as_role('gt.gpr.work.entry','operator').search([('request_token','=',token)]))

    def test_backdate_before_bundle(self):
        with self.assertRaises(ValidationError): self.submit(self.bundle(opened=True),role='supervisor',work_date='2026-01-01',backdating_reason='Too early')

    def test_rate_retirement_production_guard(self):
        self.submit(self.bundle(opened=True))
        today = fields.Date.context_today(self.env.user)
        rate = self.approved(date_start='2026-01-01',date_end=False)
        rate.write({'retirement_date':'2026-01-20','retirement_request_reason':'Would invalidate work'})
        with self.assertRaises(ValidationError): rate.action_retire()
