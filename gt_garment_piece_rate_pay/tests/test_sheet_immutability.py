from odoo.exceptions import AccessError, ValidationError
from .financial_common import FinancialCase


class TestSheetImmutability(FinancialCase):
    def test_IM01_IM02_IM03_IM07_IM09_generic_writes(self):
        self.earning()
        sheet = self.approve(self.generate())
        for vals in ({'total_earnings':1}, {'date_end':'2027-01-01'}, {'worker_ids':[(5,)]},
                     {'state':'draft'}, {'approval_snapshot':'forged'}, {'approved_by':self.users['payroll'].id}):
            with self.assertRaises(AccessError):
                sheet.with_context(gpr_internal=True, sudo=True).write(vals)

    def test_IM04_IM05_IM06_IM08_children_and_lifecycle(self):
        self.earning()
        sheet = self.approve(self.generate())
        for record in (sheet, sheet.line_ids, sheet.allocation_ids):
            with self.assertRaises(AccessError):
                record.unlink()
            with self.assertRaises(AccessError):
                record.copy()
        with self.assertRaises(ValidationError):
            sheet.action_cancel('Cannot undo approval')
        with self.assertRaises(ValidationError):
            sheet.action_return_to_draft('Cannot reopen')

    def test_IM10_IM11_IM12_master_changes(self):
        self.earning()
        sheet = self.approve(self.generate())
        before = sheet._snapshot()
        self.employee.name = 'Changed employee name'
        self.product.name = 'Changed garment description'
        self.worker.production_line_id = False
        self.approved(date_end=False,product_id=self.product.id,rate_amount=99)
        self.assertEqual(sheet._snapshot(), before)
        self.assertNotEqual(sheet.line_ids.worker_name_snapshot, self.worker.name)

    def test_child_write_blocked_even_before_approval(self):
        self.earning()
        sheet = self.generate()
        with self.assertRaises(AccessError):
            sheet.line_ids.write({'standard_earnings':1})
        with self.assertRaises(AccessError):
            sheet.allocation_ids.write({'worker_id':self.another_worker().id})

    def test_worker_filter_order_cannot_change_review_hash(self):
        self.earning()
        other = self.another_worker()
        entry = self.submit(self.bundle(opened=True),10,worker=other).with_user(self.users['manager'])
        self.review(entry,10)
        sheet = self.generate(worker_ids=[other.id,self.worker.id])
        sheet.action_submit(self.users['supervisor'].id)
        before = sheet._snapshot()
        other.employee_id.name = 'A renamed worker'
        self.employee.name = 'Z renamed worker'
        self.assertEqual(sheet._snapshot(),before)
        sheet.review_ids.with_user(self.users['supervisor']).action_review('Historical identities verified')
        sheet.with_user(self.users['manager']).action_approve()
