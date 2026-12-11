from odoo.exceptions import AccessError, ValidationError
from .financial_common import FinancialCase


class TestEarningsDispute(FinancialCase):
    def test_incorrect_worker_attribution_preserves_original_credit(self):
        earning = self.earning()
        claimant = self.another_worker()
        dispute = self.dispute(earning,worker_id=claimant.id,dispute_type='incorrect_worker_attribution')
        self.assertEqual(dispute.worker_id,claimant)
        self.assertEqual(dispute.earning_entry_id.worker_id,self.worker)
        self.assertEqual(earning.amount,250)
        dispute.action_start_investigation()
        dispute.with_user(self.users['manager']).action_resolve('operational_followup_required',
            'Investigate attribution without rewriting the immutable quality or earning source','ATTRIBUTION-CASE')
        self.assertEqual(earning.worker_id,self.worker)

    def test_disputed_quantity_must_be_whole(self):
        earning = self.earning()
        for value in (1.5,-1,float('nan')):
            with self.assertRaises(ValidationError):
                self.dispute(earning,disputed_quantity=value)

    def test_DS01_DS02_DS03_DS04_dispute_lifecycle(self):
        earning = self.earning()
        dispute = self.dispute(earning)
        self.assertEqual(dispute.earning_entry_id, earning)
        dispute.action_start_investigation()
        self.assertEqual(dispute.responsible_id, self.users['payroll'])
        dispute.with_user(self.users['manager']).action_resolve('no_financial_change','Original ledger verified')
        self.assertEqual(dispute.state,'resolved')
        self.assertEqual(dispute.resolved_by,self.users['manager'])

    def test_DS05_DS06_DS07_financial_resolution(self):
        earning = self.earning()
        dispute = self.dispute(earning)
        adjustment = self.adjustment(earning, dispute_id=dispute.id)
        with self.assertRaises(ValidationError):
            dispute.with_user(self.users['manager']).action_resolve('authorized_adjustment','Correct calculation')
        self.approve_adjustment(adjustment)
        dispute.with_user(self.users['manager']).action_resolve('authorized_adjustment','Authorized correction approved; inclusion pending')
        self.assertEqual(dispute.state,'resolved')
        self.assertEqual(adjustment.allocation_status,'available')

    def test_DS08_external_reference(self):
        dispute = self.dispute(self.earning()).with_user(self.users['manager'])
        with self.assertRaises(ValidationError):
            dispute.action_resolve('externally_handled','Handled separately')
        dispute.action_resolve('externally_handled','External evidence reviewed','EXTERNAL-CASE-12')
        self.assertEqual(dispute.external_resolution_reference,'EXTERNAL-CASE-12')

    def test_DS09_DS10_original_evidence_immutable(self):
        earning = self.earning()
        dispute = self.dispute(earning, quality_review_id=earning.source_quality_review_id.id)
        with self.assertRaises(AccessError):
            dispute.write({'worker_statement':'Rewritten statement'})
        with self.assertRaises(AccessError):
            dispute.quality_review_id.write({'accepted_quantity':1})
        dispute.write({'investigation_notes':'Preserved investigation outcome'})
        self.assertEqual(dispute.worker_statement,'I request a calculation review.')

    def test_DS11_authorization(self):
        dispute = self.dispute(self.earning())
        with self.assertRaises(AccessError):
            dispute.action_resolve('no_financial_change','Payroll cannot finalize')

    def test_DS12_duplicate_compensation(self):
        earning = self.earning()
        dispute = self.dispute(earning)
        self.approve_adjustment(self.adjustment(earning,dispute_id=dispute.id))
        duplicate = self.adjustment(earning,dispute_id=dispute.id)
        duplicate.action_submit()
        with self.assertRaises(ValidationError):
            duplicate.with_user(self.users['manager']).action_approve()

    def test_resolution_notes_required(self):
        dispute = self.dispute(self.earning()).with_user(self.users['manager'])
        with self.assertRaises(ValidationError):
            dispute.action_resolve('no_financial_change','')
