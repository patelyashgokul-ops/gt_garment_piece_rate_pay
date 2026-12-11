from unittest.mock import patch
from uuid import uuid4
from odoo.exceptions import ValidationError
from .financial_common import FinancialCase


class TestEarningsSheet(FinancialCase):
    def test_SG02_SG03_SG04_SG08_single_worker_totals(self):
        earning = self.earning()
        sheet = self.generate()
        self.assertEqual(sheet.worker_count, 1)
        self.assertEqual(sheet.line_ids.worker_id, self.worker)
        self.assertEqual(sheet.total_standard_earnings, earning.amount)
        self.assertEqual(sheet.total_earnings, earning.amount)
        self.assertEqual(sheet.total_accepted_quantity, 100)

    def test_SG01_multi_worker(self):
        self.earning()
        other = self.another_worker()
        entry = self.submit(self.bundle(opened=True), 50, worker=other).with_user(self.users['manager'])
        self.review(entry, 50)
        sheet = self.generate()
        self.assertEqual(sheet.worker_count, 2)
        self.assertEqual(len(sheet.line_ids), 2)
        self.assertEqual(sheet.total_earnings, 375)

    def test_SG05_SG06_SG07_SG11_financial_adjustments(self):
        earning = self.earning()
        self.approve_adjustment(self.adjustment(earning))
        self.approve_adjustment(self.adjustment(earning, amount=-10, adjustment_type='historical_earnings_correction', external_reference='Permitted error correction'))
        sheet = self.generate()
        self.assertEqual(sheet.total_positive_adjustments, 20)
        self.assertEqual(sheet.total_negative_adjustments, -10)
        self.assertEqual(sheet.total_adjustment_amount, 10)
        self.assertEqual(sheet.total_earnings, 260)
        self.assertEqual(sheet.total_accepted_quantity, 100)

    def test_SG09_rounded_zero(self):
        earning = self.earning(qty=1, rate_amount=.000001, rate_basis_qty=100)
        self.assertEqual(earning.amount, 0)
        sheet = self.generate()
        self.assertEqual(sheet.earning_entry_count, 1)
        self.assertEqual(sheet.total_earnings, 0)

    def test_SG10_missing_rate_not_zero(self):
        entry = self.production(rate=False)
        self.review(entry, 100)
        self.assertFalse(self.ledger(entry))
        self.assertEqual(self.as_role('gt.gpr.sheet', 'payroll').preview(self.scope())['candidate_earning_count'], 0)
        with self.assertRaises(ValidationError):
            self.generate()

    def test_SG12_SG13_idempotency(self):
        self.earning()
        token = uuid4().hex
        sheet = self.generate(token)
        self.assertEqual(self.generate(token), sheet)
        with self.assertRaises(ValidationError):
            self.generate(token, sheet_type='supplementary')

    def test_SG14_technical_failure_atomic(self):
        self.earning()
        service = self.as_role('gt.gpr.sheet', 'payroll')
        before = service.search_count([])
        before_alloc = self.env['gt.gpr.earning.allocation'].search_count([])
        with patch.object(type(service), '_recalculate', side_effect=RuntimeError('Injected failure')):
            with self.assertRaises(RuntimeError):
                self.generate()
        self.assertEqual(service.search_count([]), before)
        self.assertEqual(self.env['gt.gpr.earning.allocation'].search_count([]), before_alloc)

    def test_stale_preview_reports_actual_generation(self):
        self.earning()
        other = self.another_worker()
        entry = self.submit(self.bundle(opened=True),100,worker=other).with_user(self.users['manager'])
        self.review(entry,100)
        preview = self.as_role('gt.gpr.sheet','payroll').preview(self.scope())
        self.generate(worker_ids=self.worker.ids)
        actual = self.generate()
        self.assertEqual(preview['estimated_total_earnings'],500)
        self.assertEqual(actual.total_earnings,250)
        self.assertIn('"reserved_excluded":1',actual.generation_result)

    def test_RF01_RF02_RF03_RF06_refresh(self):
        entry = self.production()
        self.review(entry, 40)
        sheet = self.generate()
        self.review(entry, 60)
        sheet.action_refresh()
        self.assertEqual(sheet.earning_entry_count, 2)
        self.assertEqual(sheet.revision_number, 2)
        sheet.action_refresh()
        self.assertEqual(sheet.earning_entry_count, 2)

    def test_RF04_RF05_release_history(self):
        entry = self.production()
        self.review(entry, 40)
        self.review(entry, 60)
        sheet = self.generate()
        allocation = sheet.allocation_ids[:1]
        sheet.action_refresh(allocation.ids, 'Exclude pending investigation')
        self.assertEqual(allocation.state, 'released')
        self.assertIn(allocation, sheet.allocation_ids)
        self.assertEqual(sheet.earning_entry_count, 1)

    def test_refresh_worker_count_retains_released_history(self):
        self.earning()
        other = self.another_worker()
        entry = self.submit(self.bundle(opened=True),100,worker=other).with_user(self.users['manager'])
        self.review(entry,100)
        sheet = self.generate()
        removed = sheet.allocation_ids.filtered(lambda a:a.worker_id==other)
        sheet.action_refresh(removed.ids,'Exclude this worker pending investigation')
        self.assertEqual(sheet.worker_count,1)
        self.assertEqual(sheet.total_earnings,250)
        self.assertEqual(removed.state,'released')
        self.assertEqual(len(sheet.line_ids),2)
