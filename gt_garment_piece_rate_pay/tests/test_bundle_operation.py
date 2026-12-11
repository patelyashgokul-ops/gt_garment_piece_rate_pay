from odoo.exceptions import AccessError, UserError, ValidationError
from psycopg2 import IntegrityError
from .production_common import ProductionCase


class TestBundleOperation(ProductionCase):
    def test_B14_generation(self):
        b = self.bundle()
        self.assertEqual(b.operation_ids.operation_id.id,self.operation.id)
        self.assertEqual(b.operation_ids.planned_quantity,100)
        self.assertEqual(b.operation_ids.sequence,self.mapping.sequence)
        b.action_prepare_operations()
        self.assertEqual(len(b.operation_ids),1)

    def test_B15_line_filter(self):
        line = self.env['gt.gpr.production.line'].create({'company_id':self.company.id,'name':'Another Line','code':'ANOTHER'})
        self.assertFalse(self.bundle(production_line_id=line.id).operation_ids)

    def test_B16_duplicate(self):
        b = self.bundle()
        with self.assertRaises((IntegrityError,ValidationError)), self.cr.savepoint():
            self.as_role('gt.gpr.bundle.operation','supervisor').create({'bundle_id':b.id,'source_style_operation_id':self.mapping.id})

    def test_B21_capacity_frozen(self):
        op = self.bundle(opened=True).operation_ids
        with self.assertRaises(UserError): op.planned_quantity = 101
        with self.assertRaises(UserError): op.unlink()

    def test_B22_snapshots(self):
        b = self.bundle(opened=True)
        name = b.operation_ids.operation_name_snapshot
        self.operation.write({'name':'Renamed','active':False})
        self.mapping.active = False
        self.assertEqual(b.operation_ids.operation_name_snapshot,name)
        with self.assertRaises(ValidationError): self.submit(b)

    def test_calculated_values_protected(self):
        op = self.bundle().operation_ids
        for field in ('completed_quantity','state','company_id','operation_name_snapshot'):
            with self.assertRaises(AccessError): op.write({field:False})

    def test_draft_capacity_edit_limit(self):
        op = self.bundle().operation_ids
        with self.assertRaises(ValidationError), self.cr.savepoint():
            op.write({'planned_quantity': 101})
        self.assertEqual(op.planned_quantity, 100)
