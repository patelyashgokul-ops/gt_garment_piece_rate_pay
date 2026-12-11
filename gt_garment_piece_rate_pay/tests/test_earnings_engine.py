from unittest.mock import patch
from odoo.exceptions import AccessError,ValidationError
from .quality_common import QualityCase


class TestEarningsEngine(QualityCase):
    def test_E01_E03_bases(self):
        for basis,rate,qty,expected in [(1,4,250,1000),(10,35,125,437.5),(100,275,375,1031.25)]:
            with self.subTest(basis=basis),self.cr.savepoint():
                e=self.production(qty=qty,rate_amount=rate,rate_basis_qty=basis)
                q=self.review(e,qty);ledger=self.ledger(e)
                self.assertEqual(ledger.amount,expected)
                self.assertEqual(ledger.source_quality_review_id,q)
                self.assertFalse(ledger.source_rework_id)
                self.assertEqual(ledger.work_date,e.work_date)
                self.assertEqual(ledger.acceptance_date,ledger.earning_date)
                self.assertEqual(ledger.created_by,self.users['quality'])
                self.invariant(e)
                break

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
