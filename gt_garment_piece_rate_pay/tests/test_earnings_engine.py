from unittest.mock import patch
from odoo.exceptions import AccessError,ValidationError
from psycopg2.errors import UniqueViolation
from .quality_common import QualityCase


class TestEarningsEngine(QualityCase):
    def test_deferred_acceptance_date_survives_inspector_timezone_change(self):
        from odoo import fields
        inspector=self.users['quality']
        inspector.tz='Etc/GMT+12'
        day=fields.Date.context_today(self.as_role('gt.gpr.work.entry','quality').with_context(tz=inspector.tz))
        e=self.submit(self.bundle(opened=True,production_date=day),100,role='supervisor',work_date=day,backdating_reason='Authorized original work evidence').with_user(self.users['manager'])
        q=self.review(e,80,20)
        recovery=self.assignment(q,20)
        self.inspect(recovery,20,0)
        actual_day=fields.Date.context_today(q.with_context(tz=inspector.tz),timestamp=q.confirmed_at)
        inspector.tz='Pacific/Kiritimati'
        self.approved(date_end=False)
        e.action_resolve_rate('Historical agreement verified after inspector profile update','TZ-AUDIT')
        self.assertEqual(len(self.ledger(e)),2)
        self.assertEqual(set(self.ledger(e).mapped('acceptance_date')),{actual_day})

    def test_E12_late_financial_credit_date(self):
        from datetime import datetime, time, timedelta
        from odoo import fields
        day=fields.Date.context_today(self.env['gt.gpr.work.entry'])-timedelta(days=1)
        e=self.submit(self.bundle(opened=True,production_date=day),100,role='supervisor',work_date=day,backdating_reason='Authorized historical source').with_user(self.users['manager'])
        q=self.review(e,100,role='manager',inspection_date=day)
        # Historical unresolved acceptance fixture; no ledger exists yet.
        self.env.cr.execute('UPDATE gt_gpr_quality_review SET confirmed_at=%s,acceptance_date=%s WHERE id=%s',[datetime.combine(day,time(12)),day,q.id]);self.env.invalidate_all()
        self.approved(date_end=False)
        e.action_resolve_rate('Verified historical signed agreement','LATE-2026')
        ledger=self.ledger(e)
        self.assertEqual(ledger.work_date,day);self.assertEqual(ledger.acceptance_date,day)
        self.assertEqual(ledger.earning_date,fields.Date.context_today(e))

    def test_E18_database_source_identity(self):
        e=self.production();self.review(e,100);ledger=self.ledger(e)
        with self.assertRaises(UniqueViolation),self.cr.savepoint():
            self.env.cr.execute('INSERT INTO gt_gpr_earning_entry SELECT (jsonb_populate_record(NULL::gt_gpr_earning_entry, to_jsonb(s) || jsonb_build_object(\'id\', nextval(\'gt_gpr_earning_entry_id_seq\'),\'event_sequence\',2))).* FROM gt_gpr_earning_entry s WHERE id=%s',[ledger.id])

    def test_C12_rework_rollback(self):
        e=self.production();q=self.review(e,80,20);r=self.assignment(q,20);r.action_complete()
        with patch.object(type(self.env['gt.gpr.earning.entry']),'_credit_event',side_effect=RuntimeError('Technical recovery failure')):
            with self.assertRaises(RuntimeError):r.with_user(self.users['quality']).action_inspect(20,0)
        e.invalidate_recordset();r.invalidate_recordset()
        self.assertEqual(r.state,'completed');self.assertEqual(e.accepted_quantity,80)
        self.assertEqual(sum(self.ledger(e).mapped('accepted_quantity')),80)

    def test_C12_production_rollback(self):
        b=self.bundle(opened=True)
        with patch.object(type(self.env['gt.gpr.rate.snapshot']),'_resolve_for_entry',side_effect=RuntimeError('Technical snapshot failure')):
            with self.assertRaises(RuntimeError):self.submit(b,100)
        b.invalidate_recordset();self.assertFalse(b.work_entry_ids)
    def test_E01_per_piece(self):
        e=self.production(qty=250,rate_amount=4)
        q=self.review(e,250);ledger=self.ledger(e)
        self.assertEqual(ledger.amount,1000)
        self.assertEqual(ledger.source_quality_review_id,q)
        self.assertFalse(ledger.source_rework_id)
        self.assertEqual(ledger.work_date,e.work_date)
        self.assertEqual(ledger.acceptance_date,ledger.earning_date)
        self.assertEqual(ledger.created_by,self.users['quality'])
        self.invariant(e)

    def test_E02_per_ten(self):
        e=self.production(qty=125,rate_amount=35,rate_basis_qty=10);self.review(e,125)
        self.assertEqual(self.ledger(e).amount,437.5)

    def test_E03_per_hundred(self):
        e=self.production(qty=375,rate_amount=275,rate_basis_qty=100);self.review(e,375)
        self.assertEqual(self.ledger(e).amount,1031.25)

    def test_E05_E14_partial(self):
        e=self.production();self.review(e,40,10)
        self.assertEqual(self.ledger(e).accepted_quantity,40)
        self.assertEqual(e.uncredited_accepted_quantity,0)
        self.assertEqual(sum(self.ledger(e).mapped('amount')),100)
        self.invariant(e)

    def test_E20_E23_immutable(self):
        e=self.production();self.review(e,100);ledger=self.ledger(e)
        for action in (lambda:ledger.write({'amount':1}),ledger.unlink,ledger.copy,lambda:self.env['gt.gpr.earning.entry'].create({})):
            with self.assertRaises(AccessError):action()

    def test_C12_C14_atomic_failure(self):
        e=self.production()
        cls=type(self.env['gt.gpr.earning.entry'])
        with patch.object(cls,'_credit_event',side_effect=RuntimeError('Technical ledger failure')):
            with self.assertRaises(RuntimeError):self.review(e,100)
        e.invalidate_recordset()
        self.assertEqual(e.accepted_quantity,0);self.assertFalse(self.ledger(e))
        self.assertFalse(e.quality_review_ids.filtered(lambda q:q.state=='confirmed'))
