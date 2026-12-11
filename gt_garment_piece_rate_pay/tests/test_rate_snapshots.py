from datetime import timedelta
from uuid import uuid4
from odoo import fields
from odoo.exceptions import AccessError,ValidationError
from psycopg2.errors import UniqueViolation
from .quality_common import QualityCase


class TestRateSnapshots(QualityCase):
    def test_S05_S09_S18_historical_retired_archived(self):
        today=fields.Date.context_today(self.env['gt.gpr.rate'])
        day=today-timedelta(days=2)
        old=self.approved(date_start=day-timedelta(days=1),date_end=day,rate_amount=2)
        current=self.approved(date_start=today, date_end=False,rate_amount=9)
        old.write(dict(retirement_date=day,retirement_request_reason='Historical revision'))
        old.action_retire();old.active=False
        b=self.bundle(opened=True,production_date=day)
        e=self.submit(b,100,role='supervisor',work_date=day,backdating_reason='Authorized original work evidence').with_user(self.users['manager'])
        self.assertEqual(e.rate_snapshot_ids.rate_id,old)
        self.review(e,80,20)
        r=self.assignment(e.quality_review_ids,20);self.inspect(r,20,0)
        self.assertEqual(sum(self.ledger(e).mapped('amount')),200)
        self.assertTrue(all(x.work_date==day for x in self.ledger(e)))
        self.assertEqual(e.rate_snapshot_ids.rate_amount_snapshot,2)

    def test_S03_product_precedence(self):
        self.approved(date_end=False,rate_amount=1)
        product=self.approved(date_end=False,rate_amount=2,product_id=self.product.id)
        e=self.production(rate=False);self.assertEqual(e.rate_snapshot_ids.rate_id,product)

    def test_S02_worker_product_precedence(self):
        self.approved(date_end=False,worker_id=self.worker.id,rate_amount=2)
        specific=self.approved(date_end=False,worker_id=self.worker.id,product_id=self.product.id,rate_amount=3)
        e=self.production(rate=False);self.assertEqual(e.rate_snapshot_ids.rate_id,specific)

    def test_S11_database_uniqueness(self):
        e=self.production();s=e.rate_snapshot_ids
        with self.assertRaises(UniqueViolation),self.cr.savepoint():
            self.env.cr.execute('INSERT INTO gt_gpr_rate_snapshot SELECT (jsonb_populate_record(NULL::gt_gpr_rate_snapshot, to_jsonb(s) || jsonb_build_object(\'id\', nextval(\'gt_gpr_rate_snapshot_id_seq\')))).* FROM gt_gpr_rate_snapshot s WHERE id=%s',[s.id])

    def test_S13_conflicting_rate(self):
        rate=self.approved(date_end=False)
        duplicate=self.rate(date_end=False)
        # Simulate legacy corrupted approval data. Production must preserve evidence.
        self.env.cr.execute("UPDATE gt_gpr_rate SET state='approved',approved_by=%s,approved_at=now() WHERE id=%s",[self.users['manager'].id,duplicate.id]);self.env.invalidate_all()
        e=self.production(rate=False)
        self.assertFalse(e.rate_snapshot_ids)
        self.assertEqual(e.exception_ids.exception_type,'conflicting_rate')
        self.review(e,100);self.assertFalse(self.ledger(e))

    def test_invalid_currency_relationship(self):
        rate=self.approved(date_end=False)
        currency=self.env['res.currency'].with_context(active_test=False).search([('id','!=',self.company.currency_id.id)],limit=1)
        self.assertTrue(currency)
        self.env.cr.execute('UPDATE gt_gpr_rate SET currency_id=%s WHERE id=%s',[currency.id,rate.id]);self.env.invalidate_all()
        e=self.production(rate=False)
        self.assertFalse(e.rate_snapshot_ids)
        self.assertEqual(e.exception_ids.exception_type,'invalid_rate_configuration')
        self.review(e,100);self.assertFalse(self.ledger(e));self.assertEqual(e.accepted_quantity,100)

    def test_resolution_evidence_and_company(self):
        e=self.production(rate=False)
        with self.assertRaises(ValidationError):e.action_resolve_rate('')
        with self.assertRaises(AccessError):e.with_user(self.other_manager).with_context(allowed_company_ids=self.other_company.ids).action_resolve_rate('Foreign evidence')

    def test_retry_does_not_resolve_missing_rate(self):
        token=uuid4().hex;b=self.bundle(opened=True)
        e=self.submit(b,100,token=token)
        self.approved(date_end=False)
        retried=self.submit(b,100,token=token)
        self.assertEqual(retried,e)
        self.assertFalse(e.sudo().rate_snapshot_ids)

    def test_S01_S10_snapshot(self):
        e=self.production(rate_amount=.123456,rate_basis_qty=10)
        s=e.rate_snapshot_ids
        self.assertEqual(s.rate_amount_snapshot,.123456)
        self.assertEqual(s.work_date,e.work_date)
        self.assertEqual(s.resolution_method,'production_recording')
        self.assertEqual(s.resolved_by,self.users['operator'])
        for action in (lambda:s.write({'rate_amount_snapshot':999}),s.unlink,s.copy,lambda:self.env['gt.gpr.rate.snapshot'].create({})):
            with self.assertRaises(AccessError):action()

    def test_S02_S04_precedence(self):
        default=self.approved(date_end=False,rate_amount=1)
        self.approved(date_end=False,rate_amount=2,product_id=self.product.id)
        specific=self.approved(date_end=False,rate_amount=3,worker_id=self.worker.id)
        e=self.production(rate=False)
        self.assertEqual(e.rate_snapshot_ids.rate_id,specific)

    def test_S12_S14_deferred(self):
        e=self.production(rate=False);self.assertFalse(e.rate_snapshot_ids)
        self.review(e,80,20);self.assertFalse(self.ledger(e))
        self.assertEqual(e.earnings_state,'unresolved')
        self.approved(date_end=False)
        self.assertTrue(e.action_resolve_rate('Signed historical agreement verified','AG-2026'))
        self.assertEqual(e.rate_snapshot_ids.resolution_method,'historical_resolution')
        self.assertEqual(sum(self.ledger(e).mapped('amount')),200)
        self.assertEqual(e.earnings_state,'resolved')
        e.action_resolve_rate('Retry same authorized resolution')
        self.assertEqual(len(self.ledger(e)),1)
        self.assertTrue(all(x.state=='resolved' for x in e.exception_ids))

    def test_S15_phase2_historical(self):
        e=self.production();s=e.rate_snapshot_ids
        # Simulate pre-Phase-3 evidence in the isolated fixture only.
        self.env.cr.execute('DELETE FROM gt_gpr_rate_snapshot WHERE id=%s',[s.id]);self.env.invalidate_all()
        self.review(e,100)
        self.assertFalse(self.ledger(e))
        e.action_resolve_rate('Controlled Phase 2 historical backfill')
        self.assertEqual(e.rate_snapshot_ids.resolution_method,'historical_resolution')
        self.assertEqual(sum(self.ledger(e).mapped('accepted_quantity')),100)
