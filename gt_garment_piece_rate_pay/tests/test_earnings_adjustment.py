from odoo.exceptions import AccessError, ValidationError
from .financial_common import FinancialCase


class TestEarningsAdjustment(FinancialCase):
    def test_decimal_correction_limit_exact_boundary(self):
        earning = self.earning(qty=1,rate_amount=.3)
        for correction in (-.1,-.2):
            self.approve_adjustment(self.adjustment(earning,amount=correction,
                adjustment_type='historical_earnings_correction',external_reference='Permitted calculation correction'))
        sheet = self.generate()
        self.assertEqual(sheet.total_earnings,0)
        self.assertEqual(sheet.total_accepted_quantity,1)
        self.approve(sheet)

    def test_AD01_AD12_AD20_AD21_positive_workflow(self):
        earning = self.earning()
        original = earning.amount
        adjustment = self.approve_adjustment(self.adjustment(earning))
        self.assertEqual(adjustment.state, 'approved')
        self.assertEqual(adjustment.allocation_status, 'available')
        self.assertEqual(earning.amount, original)
        self.assertTrue(adjustment.adjustment_earning_date)
        with self.assertRaises(AccessError):
            adjustment.write({'adjustment_earning_date':'2026-01-01'})

    def test_AD02_AD17_negative_limit(self):
        earning = self.earning()
        self.approve_adjustment(self.adjustment(earning, amount=-200, adjustment_type='historical_earnings_correction', external_reference='Authorized error correction A'))
        excess = self.adjustment(earning, amount=-51, adjustment_type='historical_earnings_correction', external_reference='Authorized error correction B')
        excess.action_submit()
        with self.assertRaises(ValidationError):
            excess.with_user(self.users['manager']).action_approve()
        self.assertEqual(excess.state, 'submitted')

    def test_AD03_AD15_rework_compensation(self):
        entry = self.production()
        review = self.review(entry,80,20)
        other = self.another_worker()
        rework = self.assignment(review,20,worker=other,notes='Authorized cross-worker rework assignment')
        self.inspect(rework,15,5)
        adj = self.adjustment(worker_id=other.id, adjustment_type='rework_compensation',rework_id=rework.id,amount=15)
        self.approve_adjustment(adj)
        duplicate = self.adjustment(worker_id=other.id, adjustment_type='rework_compensation',rework_id=rework.id,amount=15)
        duplicate.action_submit()
        with self.assertRaises(ValidationError):
            duplicate.with_user(self.users['manager']).action_approve()
        self.assertEqual(sum(self.ledger(entry).mapped('amount')), 237.5)
        self.assertNotEqual(entry.exception_ids.filtered(lambda x:x.exception_type=='cross_worker_rework_compensation').state,'resolved')

    def test_AD04_AD05_AD06_AD07_AD08_invalid_inputs(self):
        earning = self.earning()
        for vals in ({'amount':0}, {'amount':float('inf')}, {'amount':float('nan')}, {'reason':''}, {'calculation_basis':''}):
            with self.assertRaises(ValidationError), self.cr.savepoint():
                self.adjustment(earning, **vals)

    def test_AD08_evidence_only_draft_requires_support_before_submission(self):
        from odoo import Command
        adjustment = self.adjustment(adjustment_type='authorized_manual_compensation')
        with self.assertRaises(ValidationError):
            adjustment.action_submit()
        attachment = self.as_role('ir.attachment','payroll').create(dict(name='Signed additional entitlement',
            raw=b'Signed compensation evidence',res_model=adjustment._name,res_id=adjustment.id))
        adjustment.write({'evidence_attachment_ids':[Command.link(attachment.id)]})
        self.approve_adjustment(adjustment)
        self.assertEqual(adjustment.state,'approved')
        self.assertEqual(self.generate().total_earnings,20)

    def test_AD09_cross_company_worker(self):
        earning = self.earning()
        other = self.env['gt.gpr.worker'].create(dict(company_id=self.other_company.id,employee_id=self.other_employee.id))
        with self.assertRaises((AccessError, ValidationError)), self.cr.savepoint():
            self.adjustment(earning,worker_id=other.id)

    def test_AD10_AD11_approval_roles(self):
        adjustment = self.adjustment(self.earning())
        adjustment.action_submit()
        with self.assertRaises(AccessError):
            adjustment.action_approve()
        own = self.adjustment(adjustment.original_earning_id).with_user(self.users['manager'])
        own._transition({'requested_by':self.users['manager'].id})
        own.action_submit()
        with self.assertRaises(AccessError):
            own.action_approve()

    def test_AD13_AD14_approved_immutable(self):
        adj = self.approve_adjustment(self.adjustment(self.earning()))
        for vals in ({'amount':1}, {'state':'draft'}, {'approved_by':self.users['payroll'].id}):
            with self.assertRaises(AccessError):
                adj.write(vals)
        with self.assertRaises(AccessError):
            adj.unlink()
        with self.assertRaises(AccessError):
            adj.copy()

    def test_AD16_case_deduplication(self):
        earning = self.earning()
        self.approve_adjustment(self.adjustment(earning,correction_case_reference='CASE-ONE'))
        duplicate = self.adjustment(earning,correction_case_reference='CASE-ONE')
        duplicate.action_submit()
        with self.assertRaises(ValidationError):
            duplicate.with_user(self.users['manager']).action_approve()

    def test_AD18_AD19_negative_worker_guard(self):
        earning = self.earning()
        self.approve(self.generate())
        self.approve_adjustment(self.adjustment(earning,amount=-10,adjustment_type='historical_earnings_correction',external_reference='Authorized error correction'))
        other = self.another_worker()
        entry = self.submit(self.bundle(opened=True),100,worker=other).with_user(self.users['manager'])
        self.review(entry,100)
        sheet = self.generate(sheet_type='supplementary')
        self.assertEqual(sheet.total_earnings,240)
        with self.assertRaises(ValidationError):
            sheet.action_submit(self.users['supervisor'].id)
        self.assertEqual(sheet.state,'draft')

    def test_AD22_included_once(self):
        earning = self.earning()
        adj = self.approve_adjustment(self.adjustment(earning))
        self.approve(self.generate())
        self.assertEqual(adj.allocation_status,'included_in_approved_sheet')
        with self.assertRaises(ValidationError):
            self.generate()
