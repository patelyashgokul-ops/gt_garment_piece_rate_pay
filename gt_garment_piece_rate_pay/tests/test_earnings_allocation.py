from psycopg2 import IntegrityError
from odoo.exceptions import AccessError, ValidationError
from .financial_common import FinancialCase


class TestEarningsAllocation(FinancialCase):
    def test_AL01_AL02_AL14_reservation_availability(self):
        earning = self.earning()
        self.assertEqual(earning.allocation_status, 'available')
        sheet = self.generate()
        self.assertEqual(earning.allocation_status, 'reserved')
        self.assertEqual(earning.current_sheet_id, sheet)
        with self.assertRaises(ValidationError):
            self.generate()
        preview = self.as_role('gt.gpr.sheet', 'payroll').preview(self.scope())
        self.assertEqual(preview['reserved_source_count'], 1)

    def test_AL03_AL08_approved_source(self):
        earning = self.earning()
        sheet = self.approve(self.generate())
        self.assertEqual(earning.allocation_status, 'included_in_approved_sheet')
        self.assertEqual(earning.approved_sheet_id, sheet)
        with self.assertRaises(AccessError):
            sheet.allocation_ids.write({'state':'released'})

    def test_AL04_database_uniqueness(self):
        self.earning()
        sheet = self.generate()
        a = sheet.allocation_ids
        with self.assertRaises(IntegrityError), self.cr.savepoint():
            self.env.cr.execute('INSERT INTO gt_gpr_earning_allocation (name,company_id,currency_id,sheet_id,sheet_line_id,worker_id,source_type,earning_entry_id,source_reference_snapshot,earning_date_snapshot,amount_snapshot,allocated_by,allocated_at,state) SELECT name,company_id,currency_id,sheet_id,sheet_line_id,worker_id,source_type,earning_entry_id,source_reference_snapshot,earning_date_snapshot,amount_snapshot,allocated_by,allocated_at,state FROM gt_gpr_earning_allocation WHERE id=%s',[a.id])

    def test_AL05_AL06_AL07_cancel_release(self):
        earning = self.earning()
        sheet = self.generate()
        sheet.action_cancel('Duplicate preparation')
        self.assertEqual(sheet.allocation_ids.state, 'released')
        self.assertEqual(earning.allocation_status, 'available')
        self.assertEqual(self.generate().allocation_ids.earning_entry_id, earning)
        self.assertEqual(len(earning.allocation_ids), 2)

    def test_AL09_no_partial_or_manual_allocation(self):
        self.earning()
        allocation = self.generate().allocation_ids
        with self.assertRaises(AccessError):
            allocation.copy()
        with self.assertRaises(AccessError):
            allocation.write({'amount_snapshot':1})
        with self.assertRaises(AccessError):
            self.as_role('gt.gpr.earning.allocation','payroll').create({})

    def test_AL10_AL11_AL12_AL13_adjustment_eligibility(self):
        earning = self.earning()
        adj = self.adjustment(earning)
        self.assertFalse(self.generate().adjustment_ids)
        adj.action_submit()
        adj.with_user(self.users['manager']).action_reject('No entitlement verified')
        self.assertEqual(adj.state, 'rejected')
        cancelled = self.adjustment(earning)
        cancelled.action_cancel('Withdrawn request')
        approved = self.approve_adjustment(self.adjustment(earning))
        sheet = self.generate()
        self.assertEqual(sheet.adjustment_ids, approved)
        self.assertEqual(approved.allocation_status, 'reserved')
        with self.assertRaises(ValidationError):
            self.generate()
