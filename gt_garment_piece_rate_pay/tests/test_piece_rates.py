from datetime import date
from decimal import Decimal
from psycopg2.errors import CheckViolation, NotNullViolation

from odoo.exceptions import AccessError, UserError, ValidationError

from .common import GPRCase


class TestPieceRates(GPRCase):
    def test_t15_valid_draft(self):
        rate = self.rate()
        self.assertEqual(rate.state,'draft')
        self.assertEqual(rate.currency_id,self.company.currency_id)
        self.assertFalse(rate.approved_by)
        self.assertEqual(self.resolve()['status'],'missing_rate')

    def test_t16_nonpositive_rate(self):
        for amount in (0,-1):
            with self.assertRaises((ValidationError,CheckViolation)), self.cr.savepoint():
                self.rate(rate_amount=amount)

    def test_t17_nonfinite_rate(self):
        for amount in (float('nan'),float('inf'),float('-inf')):
            with self.assertRaises(ValidationError), self.cr.savepoint():
                self.rate(rate_amount=amount)
        rate=self.rate()
        with self.assertRaises(ValidationError):
            rate.write({'rate_amount':float('nan')})

    def test_t18_unsupported_basis(self):
        for qty in (0,-1,2,50,1.5,10.9,True):
            with self.assertRaises(ValidationError), self.cr.savepoint():
                self.rate(rate_basis_qty=qty)

    def test_t19_invalid_dates(self):
        with self.assertRaises((ValidationError,CheckViolation)), self.cr.savepoint():
            self.rate(date_end='2025-12-31')
        with self.assertRaises((ValidationError,NotNullViolation)), self.cr.savepoint():
            self.rate(date_start=False)

    def test_t20_approval(self):
        rate=self.approved()
        self.assertEqual(rate.state,'approved')
        self.assertEqual(rate.approved_by,self.users['manager'])
        self.assertTrue(rate.approved_at)
        self.assertTrue(rate.message_ids)
        with self.assertRaises(ValidationError):
            self.rate(agreement_reference='  ').action_approve()

    def test_t21_unauthorized_approval(self):
        rate=self.rate()
        for role in ('operator','supervisor','quality','payroll'):
            with self.assertRaises(AccessError):
                rate.with_user(self.users[role]).action_approve()

    def test_t22_generic_approval_bypass(self):
        rate=self.rate()
        for values in ({'state':'approved'},{'approved_by':self.users['manager'].id},{'approved_at':'2026-01-01 00:00:00'}):
            with self.assertRaises(AccessError), self.cr.savepoint():
                self.rate(**values)
            with self.assertRaises(AccessError):
                rate.with_context(gpr_approval=True, bypass_security=True).write(values)
        with self.assertRaises(AccessError):
            rate.copy({'state':'approved'})
        approved=self.approved()
        copy=approved.copy()
        self.assertEqual(copy.state,'draft')
        self.assertFalse(copy.approved_by)
        injected=self.as_role('gt.gpr.rate','payroll').with_context(default_state='approved',
            default_approved_by=self.users['manager'].id,default_approved_at='2026-01-01 00:00:00').create({
                'operation_id':self.operation.id,'date_start':'2026-01-01','rate_amount':3,'agreement_reference':'Context injection'})
        self.assertEqual(injected.state,'draft')
        self.assertFalse(injected.approved_by)
        self.assertFalse(injected.approved_at)
        no_reference=self.rate(agreement_reference=False)
        self.env.flush_all()
        with self.assertRaises(CheckViolation), self.cr.savepoint():
            self.cr.execute('UPDATE gt_gpr_rate SET state=%s,approved_by=%s,approved_at=now() WHERE id=%s',
                            ['approved',self.users['manager'].id,no_reference.id])

    def test_t23_overlap(self):
        self.approved()
        with self.assertRaises(ValidationError):
            self.rate(date_start='2026-01-15').action_approve()

    def test_t24_nonoverlap(self):
        self.approved()
        next_rate=self.approved(date_start='2026-02-01', date_end='2026-02-28')
        self.assertEqual(next_rate.state,'approved')

    def test_t25_open_ended_overlap(self):
        self.approved(date_end=False)
        with self.assertRaises(ValidationError):
            self.rate(date_start='2027-01-01',date_end=False).action_approve()

    def test_t26_inclusive_boundaries(self):
        rate=self.approved()
        self.assertEqual(self.resolve(date(2026,1,1))['rate'],rate)
        self.assertEqual(self.resolve(date(2026,1,31))['rate'],rate)
        self.assertEqual(self.resolve(date(2026,2,1))['status'],'missing_rate')
        with self.assertRaises(ValidationError):
            self.rate(date_start='2026-01-31',date_end=False).action_approve()

    def test_t27_worker_precedence(self):
        self.approved()
        self.approved(product_id=self.product.id)
        worker_rate=self.approved(worker_id=self.worker.id)
        self.assertEqual(self.resolve()['rate'],worker_rate)
        specific=self.approved(worker_id=self.worker.id,product_id=self.product.id)
        self.assertEqual(self.resolve()['rate'],specific)

    def test_t28_product_precedence(self):
        self.approved()
        product_rate=self.approved(product_id=self.product.id)
        self.assertEqual(self.resolve()['rate'],product_rate)

    def test_t29_default_fallback(self):
        rate=self.approved()
        self.assertEqual(self.resolve()['rate'],rate)

    def test_t30_missing_rate(self):
        self.assertEqual(self.resolve()['status'],'missing_rate')
        self.assertFalse(self.resolve()['rate'])
        with self.assertRaises(ValidationError):
            self.as_role('gt.gpr.rate','manager')._resolve_rate(self.company,self.worker,self.product,self.operation,False)

    def test_t31_historical_lookup(self):
        historical=self.approved()
        self.approved(date_start='2026-02-01',date_end=False,rate_amount=9)
        historical.active=False
        self.worker.active=False
        self.operation.active=False
        self.assertEqual(self.resolve()['rate'],historical)
        self.assertEqual(self.resolve(date(2025,12,31))['status'],'missing_rate')

    def test_t32_approved_immutable(self):
        rate=self.approved()
        for values in ({'rate_amount':10},{'rate_basis_qty':10},{'date_start':'2026-01-02'}, {'date_end':False}, {'product_id':self.product.id}, {'worker_id':self.worker.id}, {'company_id':self.other_company.id}, {'agreement_reference':'replacement'}):
            with self.assertRaises(UserError):
                rate.write(values)
        with self.assertRaises(AccessError):
            rate.state='draft'

    def test_t33_approved_deletion(self):
        with self.assertRaises((AccessError,UserError)):
            self.approved().unlink()

    def test_t34_retirement_history(self):
        rate=self.approved(date_end=False)
        rate.write({'retirement_date':'2026-01-20','retirement_request_reason':'Replaced agreed rate'})
        rate.action_retire()
        self.assertEqual(rate.state,'retired')
        self.assertEqual(rate.date_end,date(2026,1,20))
        self.assertEqual(rate.retired_by,self.users['manager'])
        self.assertTrue(rate.retired_at)
        self.assertEqual(self.resolve(date(2026,1,20))['rate'],rate)
        self.assertEqual(self.resolve(date(2026,1,21))['status'],'missing_rate')
        with self.assertRaises(ValidationError):
            self.rate(date_end='2026-01-05').action_approve()
        self.approved(date_start='2026-01-21',date_end=False)

    def test_t35_unauthorized_retirement(self):
        rate=self.approved()
        rate.write({'retirement_date':'2026-01-20','retirement_request_reason':'Revision'})
        with self.assertRaises(AccessError):
            rate.with_user(self.users['payroll']).action_retire()
        with self.assertRaises(AccessError):
            rate.write({'retired_by':self.users['manager'].id})

    def test_t36_per_piece(self):
        self.assertEqual(self.rate(rate_amount=2)._calculate_amount(7)['amount'],14)

    def test_t37_per_ten(self):
        self.assertEqual(self.rate(rate_amount=3,rate_basis_qty=10)._calculate_amount(5)['amount'],1.5)

    def test_t38_per_hundred(self):
        self.assertEqual(self.rate(rate_amount=7,rate_basis_qty=100)._calculate_amount(50)['amount'],3.5)

    def test_t39_fractional_precision(self):
        result=self.rate(rate_amount=0.123456,rate_basis_qty=10)._calculate_amount(100)
        self.assertEqual(result['unrounded_amount'],Decimal('1.234560'))
        self.assertEqual(result['amount'],self.company.currency_id.round(1.23456))

    def test_t40_currency_rounding(self):
        rate=self.rate(rate_amount=0.335)
        self.assertEqual(rate._calculate_amount(3)['unrounded_amount'],Decimal('1.005'))
        self.assertEqual(rate._calculate_amount(3)['amount'],1.01)
        rate.rate_amount=0.000001
        self.assertEqual(rate._calculate_amount(1000000)['amount'],1)
        for qty in (-1,0.5,float('nan'),float('inf')):
            with self.assertRaises(ValidationError):
                rate._calculate_amount(qty)
        zero=self.env['res.currency'].create({'name':'GZ0','symbol':'Z','rounding':1})
        self.company.currency_id=zero
        rate.rate_amount=2.5
        self.assertEqual(rate._calculate_amount(1)['amount'],3)
        nickel=self.env['res.currency'].create({'name':'GN5','symbol':'N','rounding':0.05})
        self.company.currency_id=nickel
        rate.rate_amount=1.025
        self.assertEqual(rate._calculate_amount(1)['amount'],1.05)

    def test_cancelled_and_draft_ineligible(self):
        self.rate()
        self.rate().action_cancel()
        self.assertEqual(self.resolve()['status'],'missing_rate')

    def test_conflict_result_is_explicit(self):
        # Deliberate legacy-corruption fixture, not an ORM bypass available to users.
        first=self.approved()
        second=self.rate()
        self.env.flush_all()
        self.cr.execute('UPDATE gt_gpr_rate SET state=%s,approved_by=%s,approved_at=now() WHERE id=%s', ['approved',self.users['manager'].id,second.id])
        second.invalidate_recordset()
        self.assertEqual(self.resolve()['status'],'conflicting_rate')
        self.assertFalse(self.resolve()['rate'])

    def test_retirement_inputs_and_audit(self):
        rate=self.approved(date_end=False)
        with self.assertRaises(ValidationError):
            rate.action_retire()
        rate.write({'retirement_date':'2025-12-31','retirement_request_reason':'Too early'})
        with self.assertRaises(ValidationError):
            rate.action_retire()
        rate.write({'retirement_date':'2099-01-01'})
        with self.assertRaises(ValidationError):
            rate.action_retire()

    def test_company_currency_preserves_historical_agreement(self):
        currency=self.env['res.currency'].create({'name':'GRH','symbol':'H','rounding':0.01,'active':True})
        rate=self.approved()
        original=rate.currency_id
        with self.assertRaises(ValidationError):
            self.company.currency_id=currency
        rate.write({'retirement_date':'2026-01-20','retirement_request_reason':'Historical currency guard'})
        rate.action_retire()
        rate.active=False
        with self.assertRaises(ValidationError):
            self.company.currency_id=currency
        self.assertEqual(rate.currency_id,original)
