from odoo.exceptions import AccessError, ValidationError
from .financial_common import FinancialCase


class TestSheetReview(FinancialCase):
    def test_adjustment_only_review_preserves_worker_identity_without_amounts(self):
        earning = self.earning()
        self.approve(self.generate())
        self.approve_adjustment(self.adjustment(earning))
        sheet = self.generate()
        sheet.action_submit(self.users['supervisor'].id)
        review = sheet.review_ids.with_user(self.users['supervisor'])
        self.assertIn(self.worker.name,review.operational_review_lines)
        self.assertIn('Accepted operation-pieces: 0',review.operational_review_lines)
        self.assertNotIn('calculation_basis',review.operational_review_lines)
        self.assertEqual(review.production_source_count,0)
        self.assertEqual(review.accepted_operation_quantity,0)
    def test_AP01_AP03_review_task(self):
        self.earning()
        sheet = self.generate()
        sheet.action_submit(self.users['supervisor'].id)
        self.assertEqual(sheet.state, 'submitted')
        review = sheet.review_ids
        sheet.action_submit(self.users['supervisor'].id)
        self.assertEqual(len(sheet.review_ids), 1)
        self.assertEqual(review.revision_number, sheet.revision_number)
        self.assertEqual(review.assigned_reviewer_id, self.users['supervisor'])
        self.assertEqual(len(review.sudo().activity_ids), 1)

    def test_AP04_sanitized_model(self):
        self.earning()
        sheet = self.generate()
        sheet.action_submit(self.users['supervisor'].id)
        review = sheet.review_ids.with_user(self.users['supervisor'])
        metadata = review.fields_get()
        self.assertNotIn('sheet_id', metadata)
        self.assertNotIn('snapshot_fingerprint', metadata)
        for token in ('amount', 'earnings', 'rate_amount'):
            self.assertNotIn(token, review.operational_review_lines)
        with self.assertRaises(AccessError):
            review.read(['sheet_id'])
        for kind in ('list', 'form', 'search'):
            arch = review.get_view(view_type=kind)['arch']
            self.assertNotIn('sheet_id', arch)
            self.assertNotIn('amount', arch)

    def test_AP05_wrong_reviewer(self):
        self.earning()
        sheet = self.generate()
        sheet.action_submit(self.users['supervisor'].id)
        with self.assertRaises(AccessError):
            sheet.review_ids.with_user(self.users['manager']).action_review('Unauthorized assignment')

    def test_AP06_valid_confirmation(self):
        self.earning()
        sheet = self.generate()
        self.reviewed(sheet)
        self.assertEqual(sheet.state, 'reviewed')
        self.assertEqual(sheet.reviewed_by, self.users['supervisor'])

    def test_AP11_revision_mismatch(self):
        self.earning()
        sheet = self.generate()
        sheet.action_submit(self.users['supervisor'].id)
        self.cr.execute('UPDATE gt_gpr_sheet_review SET revision_number=revision_number+1 WHERE id=%s',[sheet.review_ids.id])
        sheet.review_ids.invalidate_recordset()
        with self.assertRaises(ValidationError):
            sheet.review_ids.with_user(self.users['supervisor']).action_review('Reviewed')

    def test_AP13_AP14_AP15_return_resubmit(self):
        self.earning()
        sheet = self.generate()
        sheet.action_submit(self.users['supervisor'].id)
        review = sheet.review_ids
        with self.assertRaises(ValidationError):
            review.with_user(self.users['supervisor']).action_review('', True)
        review.with_user(self.users['supervisor']).action_review('Check production evidence', True)
        self.assertEqual(sheet.state, 'draft')
        self.assertEqual(sheet.revision_number, 2)
        self.assertEqual(review.state, 'returned')
        self.assertFalse(sheet.submitted_snapshot_hash)
        self.assertEqual(sheet.allocation_ids.state, 'reserved')
        sheet.action_submit(self.users['supervisor'].id)
        self.assertEqual(len(sheet.review_ids), 2)

    def test_RF07_RF08_RF09_refresh_states(self):
        self.earning()
        sheet = self.generate()
        sheet.action_submit(self.users['supervisor'].id)
        with self.assertRaises(ValidationError):
            sheet.action_refresh()
        sheet.review_ids.with_user(self.users['supervisor']).action_review('Production checked')
        with self.assertRaises(ValidationError):
            sheet.action_refresh()
        sheet.with_user(self.users['manager']).action_approve()
        with self.assertRaises(ValidationError):
            sheet.action_refresh()
