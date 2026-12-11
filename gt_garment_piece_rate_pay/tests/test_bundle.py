from odoo.exceptions import AccessError, UserError, ValidationError
from psycopg2 import IntegrityError
from .production_common import ProductionCase


class TestBundle(ProductionCase):
    def test_B01_valid_draft(self):
        b = self.bundle()
        self.assertEqual(b.state, 'draft')
        self.assertEqual(b.quantity, 100)

    def test_B02_unique_reference(self):
        self.assertNotEqual(self.bundle().name, self.bundle().name)

    def test_B03_unique_barcode(self):
        self.assertNotEqual(self.bundle().barcode, self.bundle().barcode)

    def test_B04_duplicate_barcode(self):
        b = self.bundle()
        with self.assertRaises((IntegrityError, ValidationError)), self.cr.savepoint():
            self.bundle(barcode=b.barcode)

    def test_B05_zero(self):
        with self.assertRaises(ValidationError): self.bundle(quantity=0)

    def test_B06_negative(self):
        with self.assertRaises(ValidationError): self.bundle(quantity=-1)

    def test_B07_fractional(self):
        with self.assertRaises(ValidationError): self.bundle(quantity=1.5)

    def test_B08_company_product(self):
        with self.assertRaises((AccessError,ValidationError)), self.cr.savepoint(): self.bundle(product_id=self.other_product.id)

    def test_B09_company_line(self):
        line = self.env['gt.gpr.production.line'].create({'name':'Other','code':'OTHER','company_id':self.other_company.id})
        with self.assertRaises((AccessError,ValidationError)), self.cr.savepoint(): self.bundle(production_line_id=line.id)

    def _mo(self, **values):
        vals = dict(product_id=self.product.id, company_id=self.company.id, product_qty=100, product_uom_id=self.product.uom_id.id)
        vals.update(values)
        return self.env['mrp.production'].with_company(self.company).create(vals)

    def test_B10_valid_mo(self):
        mo = self._mo()
        self.assertEqual(self.bundle(production_order_id=mo.id).production_order_id.id,mo.id)

    def test_B11_mo_product(self):
        p = self.env['product.product'].create({'name':'Other garment'})
        mo = self._mo(product_id=p.id)
        with self.assertRaises(ValidationError), self.cr.savepoint(): self.bundle(production_order_id=mo.id)

    def test_B12_mo_company(self):
        mo = self._mo(company_id=self.other_company.id)
        with self.assertRaises((AccessError,ValidationError)), self.cr.savepoint(): self.bundle(production_order_id=mo.id)

    def test_B13_cancelled_mo(self):
        mo = self._mo()
        mo.action_cancel()
        with self.assertRaises(ValidationError), self.cr.savepoint(): self.bundle(production_order_id=mo.id)

    def test_B17_no_operations(self):
        with self.assertRaises(ValidationError): self.bundle(prepared=False).action_open()

    def test_B18_open(self):
        b = self.bundle(opened=True)
        self.assertEqual(b.state,'open')
        self.assertEqual(b.opened_by,self.users['supervisor'])
        self.assertTrue(b.opened_at)

    def test_B19_unauthorized_open(self):
        with self.assertRaises(AccessError): self.bundle().with_user(self.users['operator']).action_open()

    def test_B20_opened_identity(self):
        b = self.bundle(opened=True)
        for key,val in [('quantity',101),('barcode','OTHER'),('product_id',self.product.id),('production_order_id',False),('company_id',self.company.id)]:
            with self.assertRaises(UserError): b.write({key:val})

    def test_B23_copy(self):
        b = self.bundle(opened=True)
        self.submit(b)
        copy = b.copy()
        self.assertEqual(copy.state,'draft')
        self.assertNotEqual(copy.name,b.name)
        self.assertNotEqual(copy.barcode,b.barcode)
        self.assertFalse(copy.work_entry_ids)
        self.assertFalse(copy.opened_at)

    def test_L01_complete_closure(self):
        b = self.bundle(opened=True)
        self.submit(b,100)
        b.action_close()
        self.assertEqual(b.state,'closed')
        self.assertTrue(b.closed_at)

    def test_L02_incomplete_closure(self):
        with self.assertRaises(UserError): self.bundle(opened=True).action_close()

    def test_L03_unauthorized_closure(self):
        with self.assertRaises(AccessError): self.bundle(opened=True).with_user(self.users['operator']).action_close()

    def test_L04_reopen(self):
        b = self.bundle(opened=True)
        self.submit(b,100)
        b.action_close()
        closed = b.closed_at
        b = b.with_user(self.users['manager'])
        with self.assertRaises(ValidationError): b.action_reopen()
        b.reopen_reason = 'Correct production mistake'
        b.action_reopen()
        self.assertEqual(b.state,'open')
        self.assertEqual(b.closed_at,closed)
        self.assertTrue(b.message_ids)

    def test_L05_unauthorized_reopen(self):
        with self.assertRaises(AccessError): self.bundle().action_reopen()

    def test_L06_cancel(self):
        b = self.bundle()
        b.cancellation_reason = 'Order withdrawn'
        b.action_cancel()
        self.assertEqual(b.state,'cancelled')

    def test_L07_cancel_history(self):
        b = self.bundle(opened=True)
        self.submit(b).with_user(self.users['supervisor']).action_void('Mistake')
        b.cancellation_reason = 'Not permitted'
        with self.assertRaises(ValidationError): b.action_cancel()

    def test_L08_state_bypass(self):
        b = self.bundle()
        with self.assertRaises(AccessError): b.with_context(bypass=True).write({'state':'open'})
        with self.assertRaises(AccessError): self.bundle(state='open')

    def test_identifiers_and_history(self):
        for key in ('name','barcode'):
            with self.assertRaises(ValidationError): self.bundle(**{key:'  '})
        b = self.bundle(opened=True)
        with self.assertRaises(UserError): b.unlink()
        draft = self.bundle()
        draft.unlink()
        self.assertFalse(draft.exists())
