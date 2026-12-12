from datetime import timedelta
from odoo.exceptions import AccessError, ValidationError
from .financial_common import FinancialCase
from ..models.bundle import production_today


class TestFinancialIntegration(FinancialCase):
    def test_business_scenario_21350(self):
        currency = self.env.ref('base.INR')
        currency.active = True
        self.company.currency_id = currency
        self.approved(date_end=False,rate_amount=3)
        second, third = self.another_worker(), self.another_worker()
        self.approved(date_end=False,worker_id=second.id,rate_amount=4)
        bundle = self.bundle(opened=True,quantity=6400)
        earnings = self.env['gt.gpr.earning.entry']
        for worker, quantity in ((self.worker,2500),(second,1800),(third,2100)):
            entry = self.submit(bundle,quantity,worker=worker).with_user(self.users['manager'])
            self.review(entry,quantity)
            earnings |= self.ledger(entry)
        for worker, compensation in ((self.worker,200),(third,150)):
            original = earnings.filtered(lambda e:e.worker_id==worker)
            self.approve_adjustment(self.adjustment(original,worker_id=worker.id,amount=compensation))
        today = production_today(self.as_role('gt.gpr.sheet','payroll'))
        monday = today-timedelta(days=today.weekday())
        wizard = self.as_role('gt.gpr.sheet.generate.wizard', 'payroll').create(
            self.scope(period_type='weekly', date_start=monday, date_end=monday+timedelta(days=6)))
        self.assertEqual(wizard.candidate_worker_count, 3)
        self.assertEqual(wizard.candidate_earning_count, 3)
        self.assertEqual(wizard.candidate_adjustment_count, 2)
        self.assertEqual(wizard.estimated_total_earnings, 21350)
        sheet = self.as_role('gt.gpr.sheet', 'payroll').browse(wizard.action_generate()['res_id'])
        self.assertEqual(sheet.worker_count,3)
        self.assertEqual(sheet.total_accepted_quantity,6400)
        self.assertEqual(sheet.total_standard_earnings,21000)
        self.assertEqual(sheet.total_positive_adjustments,350)
        self.assertEqual(sheet.total_earnings,21350)
        self.assertEqual(sheet.currency_id,currency)
        with self.assertRaises(ValidationError): self.generate()
        sheet.action_submit(self.users['supervisor'].id)
        review = sheet.review_ids.with_user(self.users['supervisor'])
        self.assertEqual(review.accepted_operation_quantity, 6400)
        self.assertNotIn('sheet_id', review.fields_get())
        self.assertNotIn('21350', review.operational_review_lines)
        review.action_review('Verified all three worker quantities')
        sheet = sheet.with_user(self.users['manager'])
        self.assertEqual(len(sheet.allocation_ids), 5)
        sheet.action_approve()
        self.assertEqual(set(sheet.allocation_ids.mapped('state')),{'approved'})
        with self.assertRaises(AccessError): sheet.write({'total_earnings':0})
        with self.assertRaises(ValidationError): sheet.action_cancel('Forbidden after approval')
        snapshot = sheet.approval_snapshot
        original_ids = sheet.allocation_ids.ids
        source = earnings.filtered(lambda e: e.worker_id == self.worker)
        extra = self.approve_adjustment(self.adjustment(source, amount=100))
        supplementary = self.generate(
            period_type='weekly', date_start=monday, date_end=monday+timedelta(days=6),
            sheet_type='supplementary', original_sheet_id=sheet.id)
        self.assertEqual(len(supplementary.allocation_ids), 1)
        self.assertEqual(supplementary.allocation_ids.adjustment_id, extra)
        self.assertEqual(supplementary.total_accepted_quantity, 0)
        supplementary = self.approve(supplementary)
        self.assertEqual(supplementary.allocation_ids.state, 'approved')
        self.assertEqual(supplementary.total_earnings, 100)
        sheet.invalidate_recordset()
        self.assertEqual(sheet.approval_snapshot, snapshot)
        self.assertEqual(sheet.allocation_ids.ids, original_ids)
        self.assertEqual(sheet.total_earnings, 21350)
        self.assertEqual(sheet.total_earnings + supplementary.total_earnings, 21450)
