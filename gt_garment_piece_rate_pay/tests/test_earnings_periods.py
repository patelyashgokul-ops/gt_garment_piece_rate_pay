from datetime import timedelta
from odoo import fields
from odoo.exceptions import ValidationError
from .financial_common import FinancialCase


class TestEarningsPeriods(FinancialCase):
    def test_EP01_EP02_EP03_EP04_period_defaults(self):
        wizard = self.as_role('gt.gpr.sheet.generate.wizard', 'payroll')
        for kind, expected in [('daily', ('2026-01-15','2026-01-15')), ('weekly',('2026-01-12','2026-01-18')),
                               ('monthly',('2026-01-01','2026-01-31')), ('custom',('2026-01-15','2026-01-15'))]:
            record = wizard.new(dict(company_id=self.company.id, period_type=kind, date_start='2026-01-15', date_end='2026-01-15'))
            record._onchange_period()
            self.assertEqual((str(record.date_start), str(record.date_end)), expected)

    def test_EP05_invalid_range(self):
        with self.assertRaises(ValidationError):
            self.generate(date_start='2026-02-01', date_end='2026-01-01')

    def test_EP06_EP08_inclusive_earning_date(self):
        earning = self.earning()
        sheet = self.generate(date_start=earning.earning_date, date_end=earning.earning_date)
        self.assertEqual(sheet.allocation_ids.earning_entry_id, earning)
        self.assertNotEqual(earning.work_date, earning.earning_date)

    def test_EP07_future_excluded(self):
        self.earning()
        tomorrow = fields.Date.today() + timedelta(days=2)
        with self.assertRaises(ValidationError):
            self.generate(date_start=tomorrow, date_end=tomorrow)

    def test_EP09_worker_filter(self):
        self.earning()
        with self.assertRaises(ValidationError):
            self.generate(worker_ids=self.another_worker().ids)

    def test_EP10_historical_line(self):
        self.earning()
        other_line = self.env['gt.gpr.production.line'].create(dict(name='New line',company_id=self.company.id))
        self.worker.production_line_id = other_line
        sheet = self.generate(production_line_ids=self.line.ids)
        self.assertEqual(sheet.worker_count, 1)

    def test_EP11_archived_disabled_worker(self):
        self.earning()
        self.worker.write(dict(active=False,piece_work_enabled=False))
        self.employee.active = False
        self.assertEqual(self.generate().worker_count, 1)

    def test_EP12_EP13_approved_exclusion_empty_rejected(self):
        self.earning()
        self.approve(self.generate())
        with self.assertRaises(ValidationError):
            self.generate()

    def test_EP14_historical_currency_mismatch(self):
        earning = self.earning()
        currency = self.env['res.currency'].with_context(active_test=False).search([('id','!=',earning.currency_id.id)],limit=1)
        # Simulate unsupported legacy data without altering source amounts.
        self.env.cr.execute('UPDATE gt_gpr_earning_entry SET currency_id=%s WHERE id=%s',[currency.id,earning.id])
        earning.invalidate_recordset()
        with self.assertRaises(ValidationError):
            self.generate()
