from odoo import Command
from unittest.mock import patch
from odoo.exceptions import AccessError, ValidationError
from .financial_common import FinancialCase


class TestSheetApproval(FinancialCase):
    def test_CC10_failed_approval_is_atomic(self):
        self.earning()
        sheet = self.reviewed(self.generate())
        with patch.object(type(sheet),'_transition',side_effect=RuntimeError('Injected approval failure')):
            with self.assertRaises(RuntimeError):
                sheet.action_approve()
        sheet.invalidate_recordset()
        self.assertEqual(sheet.state,'reviewed')
        self.assertEqual(sheet.allocation_ids.state,'reserved')

    def test_CC11_failed_cancellation_is_atomic(self):
        self.earning()
        sheet = self.generate()
        with patch.object(type(sheet),'_transition',side_effect=RuntimeError('Injected cancellation failure')):
            with self.assertRaises(RuntimeError):
                sheet.action_cancel('Technical rollback test')
        sheet.invalidate_recordset()
        self.assertEqual(sheet.state,'draft')
        self.assertEqual(sheet.allocation_ids.state,'reserved')
    def test_AP07_review_required(self):
        self.earning()
        sheet = self.generate().with_user(self.users['manager'])
        with self.assertRaises(ValidationError):
            sheet.action_approve()

    def test_AP08_AP16_AP17_AP18_atomic_idempotent_approval(self):
        earning = self.earning()
        sheet = self.approve(self.generate())
        actor, timestamp = sheet.approved_by, sheet.approved_at
        self.assertEqual(sheet.state, 'approved')
        self.assertEqual(sheet.allocation_ids.state, 'approved')
        self.assertTrue(sheet.approval_snapshot_hash)
        self.assertEqual(earning.amount, sheet.total_earnings)
        sheet.action_approve()
        self.assertEqual((sheet.approved_by, sheet.approved_at), (actor, timestamp))

    def test_AP09_AP10_self_approval_overlapping_roles(self):
        self.earning()
        manager_group = self.env.ref('gt_garment_piece_rate_pay.group_manager')
        self.users['payroll'].group_ids = [Command.link(manager_group.id)]
        sheet = self.reviewed(self.generate()).with_user(self.users['payroll'])
        with self.assertRaises(AccessError):
            sheet.action_approve()
        self.users['supervisor'].group_ids = [Command.link(manager_group.id)]
        with self.assertRaises(AccessError):
            sheet.with_user(self.users['supervisor']).action_approve()

    def test_AP12_snapshot_modified(self):
        self.earning()
        sheet = self.reviewed(self.generate())
        self.cr.execute('UPDATE gt_gpr_sheet SET total_earnings=total_earnings+1 WHERE id=%s',[sheet.id])
        sheet.invalidate_recordset()
        with self.assertRaises(ValidationError):
            sheet.action_approve()
        self.assertEqual(sheet.allocation_ids.state, 'reserved')

    def test_EX01_EX03_EX04_EX05_EX06_EX07_partial_approval(self):
        self.earning()
        entry = self.submit(self.bundle(opened=True),10,role='manager')
        # Existing approved rate means rate=False still resolves that rate.
        # Use an explicit internal financial exception to test excluded evidence.
        issue = self.env['gt.gpr.exception']._raise_condition(entry, 'unresolved_accepted_quantity', 'Uncredited source requires investigation')
        sheet = self.reviewed(self.generate())
        self.assertGreater(sheet.unresolved_exception_count, 0)
        with self.assertRaises(ValidationError):
            sheet.action_approve()
        sheet.action_approve('Approve independently valid sources; excluded entitlement remains pending')
        self.assertIn(str(issue.id), sheet.approval_snapshot)
        self.assertNotEqual(issue.state, 'resolved')
        self.assertTrue(sheet.partial_approval_required)

    def test_EX_unrelated_worker_scope(self):
        self.earning()
        other = self.another_worker()
        e = self.submit(self.bundle(opened=True), 10, worker=other).with_user(self.users['manager'])
        self.env['gt.gpr.exception']._raise_condition(e,'unresolved_accepted_quantity','Other worker issue')
        sheet = self.generate(worker_ids=self.worker.ids)
        self.assertEqual(sheet.unresolved_exception_count, 0)

    def test_cancellation_requires_manager_after_submission(self):
        self.earning()
        sheet = self.generate()
        sheet.action_submit(self.users['supervisor'].id)
        with self.assertRaises(AccessError):
            sheet.action_cancel('Not authorized')
        sheet.with_user(self.users['manager']).action_cancel('Manager cancelled before approval')
        self.assertEqual(sheet.state, 'cancelled')
        self.assertEqual(sheet.allocation_ids.state, 'released')
