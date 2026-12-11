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
        sheet = self.generate(period_type='weekly',date_start=monday,date_end=monday+timedelta(days=6))
        self.assertEqual(sheet.worker_count,3)
        self.assertEqual(sheet.total_accepted_quantity,6400)
        self.assertEqual(sheet.total_standard_earnings,21000)
        self.assertEqual(sheet.total_positive_adjustments,350)
        self.assertEqual(sheet.total_earnings,21350)
        self.assertEqual(sheet.currency_id,currency)
        with self.assertRaises(ValidationError): self.generate()
        sheet = self.approve(sheet)
        self.assertEqual(set(sheet.allocation_ids.mapped('state')),{'approved'})
        with self.assertRaises(AccessError): sheet.write({'total_earnings':0})
        with self.assertRaises(ValidationError): sheet.action_cancel('Forbidden after approval')
