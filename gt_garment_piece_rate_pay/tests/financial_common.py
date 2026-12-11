from uuid import uuid4
from odoo import fields
from odoo.tests import tagged
from .quality_common import QualityCase
from ..models.bundle import production_today


@tagged('phase4')
class FinancialCase(QualityCase):
    def production(self, qty=100, rate=True, **rate_values):
        if rate:
            self.approved(date_end=False, **rate_values)
        bundle = self.bundle(opened=True, quantity=qty, production_date=self.day)
        return self.submit(bundle, qty, role='manager', work_date=self.day,
            backdating_reason='Documented historical production fixture')

    def earning(self, qty=100, **values):
        entry = self.production(qty=qty, **values)
        self.review(entry, qty)
        return self.ledger(entry)

    def scope(self, **values):
        day = production_today(self.as_role('gt.gpr.sheet', 'payroll'))
        result = dict(company_id=self.company.id, period_type='daily', date_start=day, date_end=day)
        result.update(values)
        return result

    def generate(self, token=None, **values):
        return self.as_role('gt.gpr.sheet', 'payroll').generate_sheet(self.scope(**values), token or uuid4().hex)

    def reviewed(self, sheet):
        sheet.action_submit(self.users['supervisor'].id)
        review = sheet.review_ids.filtered(lambda r: r.state == 'pending')
        review.with_user(self.users['supervisor']).action_review('Production verified')
        return sheet.with_user(self.users['manager'])

    def approve(self, sheet, reason=''):
        sheet = self.reviewed(sheet)
        sheet.action_approve(reason)
        return sheet

    def adjustment(self, earning=None, **values):
        vals = dict(company_id=self.company.id, worker_id=self.worker.id,
            adjustment_type='additional_piece_earnings', amount=20, reason='Agreed additional entitlement',
            calculation_basis='Signed compensation agreement', correction_case_reference=uuid4().hex,
            original_earning_id=(earning or self.env['gt.gpr.earning.entry']).id)
        vals.update(values)
        return self.as_role('gt.gpr.adjustment', 'payroll').create(vals)

    def approve_adjustment(self, adjustment):
        adjustment.action_submit()
        adjustment.with_user(self.users['manager']).action_approve()
        return adjustment

    def dispute(self, earning=None, **values):
        vals = dict(company_id=self.company.id, worker_id=self.worker.id, dispute_type='incorrect_earnings_amount',
            worker_statement='I request a calculation review.', description='Worker reported calculation discrepancy',
            earning_entry_id=(earning or self.env['gt.gpr.earning.entry']).id)
        vals.update(values)
        return self.as_role('gt.gpr.earnings.dispute', 'payroll').create(vals)
