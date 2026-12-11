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

    def test_EX01_EX09_real_missing_rate_and_late_resolution(self):
        self.earning()
        original = self.approve(self.generate())
        snapshot = original.approval_snapshot
        operation = self.env['gt.gpr.operation'].create(dict(name='Unpriced operation',company_id=self.company.id))
        self.worker.allowed_operation_ids = [Command.link(operation.id)]
        self.env['gt.gpr.style.operation'].create(dict(company_id=self.company.id,product_id=self.product.id,operation_id=operation.id))
        bundle = self.bundle(opened=True,quantity=10)
        source = self.as_role('gt.gpr.work.entry','operator').submit_production(self.company.id,self.worker.id,
            bundle.operation_ids.filtered(lambda o:o.operation_id==operation).id,10,'unpriced-production')
        self.review(source,10)
        preview = self.as_role('gt.gpr.sheet','payroll').preview(self.scope())
        self.assertEqual(preview['candidate_earning_count'],0)
        self.assertGreater(preview['unresolved_exception_count'],0)
        self.approved(date_end=False,operation_id=operation.id,rate_amount=2)
        source.with_user(self.users['manager']).action_resolve_rate('Historical entitlement confirmed','LATE-AGREEMENT')
        supplementary = self.generate(sheet_type='supplementary',original_sheet_id=original.id)
        self.assertEqual(supplementary.total_earnings,20)
        self.approve(supplementary)
        self.assertEqual(original.approval_snapshot,snapshot)

    def test_EX02_unrelated_company_exception_excluded(self):
        self.earning()
        env = self.env(user=self.other_manager.id,context=dict(self.env.context,allowed_company_ids=self.other_company.ids))
        line = env['gt.gpr.production.line'].create(dict(name='Other source line',company_id=self.other_company.id))
        worker = env['gt.gpr.worker'].create(dict(employee_id=self.other_employee.id,company_id=self.other_company.id,
            production_line_id=line.id,allowed_operation_ids=[Command.set(self.other_operation.ids)]))
        env['gt.gpr.style.operation'].create(dict(company_id=self.other_company.id,product_id=self.product.id,operation_id=self.other_operation.id))
        bundle = env['gt.gpr.bundle'].create(dict(company_id=self.other_company.id,product_id=self.product.id,production_line_id=line.id,quantity=10))
        bundle.action_prepare_operations()
        bundle.action_open()
        source = env['gt.gpr.work.entry'].submit_production(self.other_company.id,worker.id,bundle.operation_ids.id,10,'other-company-exception')
        self.assertTrue(source.exception_ids)
        self.assertEqual(self.generate().unresolved_exception_count,0)

    def test_cancellation_requires_manager_after_submission(self):
        self.earning()
        sheet = self.generate()
        sheet.action_submit(self.users['supervisor'].id)
        with self.assertRaises(AccessError):
            sheet.action_cancel('Not authorized')
        sheet.with_user(self.users['manager']).action_cancel('Manager cancelled before approval')
        self.assertEqual(sheet.state, 'cancelled')
        self.assertEqual(sheet.allocation_ids.state, 'released')
