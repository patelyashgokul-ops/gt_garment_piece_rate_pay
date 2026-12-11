from odoo import Command
from odoo.tests import Form
from psycopg2.errors import UniqueViolation
from odoo.exceptions import AccessError, UserError, ValidationError

from .common import GPRCase


class TestMasterConfiguration(GPRCase):
    def test_t01_installed(self):
        module = self.env['ir.module.module'].search([('name','=','gt_garment_piece_rate_pay')])
        self.assertEqual(module.state, 'installed')
        self.assertEqual(module.installed_version, '20.0.2.0.0')
        self.assertEqual(module.url,'mailto:patelyash.gokul@gmail.com?subject=Schedule%20Demo%20-%20Garment%20Piece-Rate%20Pay')

    def test_t02_valid_operation(self):
        rec = self.as_role('gt.gpr.operation','manager').create({'name':' Ironing ', 'code':' iron ', 'barcode':' iron-scan '})
        self.assertEqual(rec.code, 'IRON')
        self.assertEqual(rec.barcode, 'IRON-SCAN')
        self.assertEqual(rec.company_id, self.company)
        self.assertEqual(rec.name, 'Ironing')
        with self.assertRaises(ValidationError), self.cr.savepoint():
            rec.write({'code':'  '})

    def test_t03_duplicate_operation_code(self):
        with self.assertRaises(UniqueViolation), self.cr.savepoint():
            self.env['gt.gpr.operation'].create({'name':'Duplicate', 'company_id':self.company.id, 'code':' collar '})
        self.operation.active = False
        with self.assertRaises(UniqueViolation), self.cr.savepoint():
            self.env['gt.gpr.operation'].create({'name':'Archived duplicate', 'company_id':self.company.id, 'code':'COLLAR'})

    def test_t04_duplicate_operation_barcode(self):
        with self.assertRaises(UniqueViolation), self.cr.savepoint():
            self.env['gt.gpr.operation'].create({'name':'Duplicate', 'company_id':self.company.id, 'barcode':self.operation.barcode})

    def test_t05_production_line(self):
        wc = self.env['mrp.workcenter'].create({'name':'Sewing station', 'company_id':self.company.id})
        self.line.workcenter_id = wc
        self.assertIn(wc.id,self.as_role('mrp.workcenter','supervisor').search([('id','=',wc.id)]).ids)
        self.assertEqual(self.line.supervisor_id, self.employee)
        with self.assertRaises(UniqueViolation), self.cr.savepoint():
            self.env['gt.gpr.production.line'].create({'name':'Other', 'code':' a ', 'company_id':self.company.id})
        self.line.active = False
        self.assertFalse(self.line.active)

    def test_t06_cross_company_supervisor(self):
        with self.assertRaises((ValidationError, UserError)), self.cr.savepoint():
            self.line.supervisor_id = self.other_employee
        wc = self.env['mrp.workcenter'].create({'name':'Other station', 'company_id':self.other_company.id})
        with self.assertRaises((ValidationError, UserError)), self.cr.savepoint():
            self.line.workcenter_id = wc

    def test_t07_employee_linked_worker(self):
        self.assertEqual(self.worker.name, self.employee.name)
        self.assertEqual(self.worker.employee_id, self.employee)
        self.employee.name = 'Updated work name'
        self.assertEqual(self.worker.name, 'Updated work name')
        self.assertTrue(self.worker.worker_code)
        self.assertTrue(self.worker._ensure_production_eligible(self.operation))
        with self.assertRaises(ValidationError):
            self.worker.write({'name':'Spoofed worker name'})

    def test_t08_duplicate_worker_profile(self):
        with self.assertRaises(UniqueViolation), self.cr.savepoint():
            self.env['gt.gpr.worker'].create({'employee_id':self.employee.id, 'company_id':self.company.id})

    def test_t09_duplicate_worker_barcode(self):
        employee = self.env['hr.employee'].create({'name':'Second worker', 'company_id':self.company.id})
        with self.assertRaises(UniqueViolation), self.cr.savepoint():
            self.env['gt.gpr.worker'].create({'employee_id':employee.id, 'company_id':self.company.id, 'barcode':self.worker.barcode})
        with self.assertRaises(UniqueViolation), self.cr.savepoint():
            self.env['gt.gpr.worker'].create({'employee_id':employee.id, 'company_id':self.company.id, 'worker_code':self.worker.worker_code})

    def test_t10_cross_company_employee(self):
        with self.assertRaises((ValidationError, UserError)), self.cr.savepoint():
            self.env['gt.gpr.worker'].create({'employee_id':self.other_employee.id, 'company_id':self.company.id})
        with self.assertRaises((ValidationError, UserError)), self.cr.savepoint():
            self.worker.allowed_operation_ids = [Command.set(self.other_operation.ids)]

    def test_t11_worker_archive_eligibility(self):
        self.worker.piece_work_enabled = False
        with self.assertRaises(ValidationError):
            self.worker._ensure_production_eligible()
        self.worker.write({'piece_work_enabled':True, 'active':False})
        with self.assertRaises(ValidationError):
            self.worker._ensure_production_eligible()
        self.assertTrue(self.worker.exists())
        with self.assertRaises((AccessError, UserError)):
            self.worker.unlink()

    def test_t12_style_mapping(self):
        self.assertEqual(self.mapping.product_id, self.product)
        self.assertEqual(self.mapping.operation_id, self.operation)
        self.assertEqual(self.mapping.production_line_id, self.line)
        attribute = self.env['product.attribute'].create({'name':'GPR Size', 'value_ids':[Command.create({'name':'S'}),Command.create({'name':'L'})]})
        template = self.env['product.template'].create({'name':'Variant garment', 'attribute_line_ids':[Command.create({'attribute_id':attribute.id, 'value_ids':[Command.set(attribute.value_ids.ids)]})]})
        self.assertEqual(len(template.product_variant_ids), 2)
        for product in template.product_variant_ids:
            self.env['gt.gpr.style.operation'].create({'company_id':self.company.id, 'operation_id':self.operation.id, 'product_id':product.id})

    def test_t13_duplicate_style_mapping(self):
        with self.assertRaises(UniqueViolation), self.cr.savepoint():
            self.env['gt.gpr.style.operation'].create({'company_id':self.company.id,'operation_id':self.operation.id,'product_id':self.product.id})

    def test_t14_cross_company_mapping(self):
        with self.assertRaises((ValidationError, UserError)), self.cr.savepoint():
            self.env['gt.gpr.style.operation'].create({'company_id':self.company.id,'operation_id':self.other_operation.id,'product_id':self.product.id})
        with self.assertRaises((ValidationError, UserError)), self.cr.savepoint():
            self.env['gt.gpr.style.operation'].create({'company_id':self.company.id,'operation_id':self.operation.id,'product_id':self.other_product.id})

    def test_master_history_and_automatic_identifiers(self):
        records = self.env['gt.gpr.operation'].create([{'name':str(i),'company_id':self.company.id} for i in range(50)])
        self.assertEqual(len(set(records.mapped('barcode'))),50)
        self.assertEqual(len(set(records.mapped('code'))),50)
        for record in (self.operation,self.line,self.mapping):
            with self.assertRaises((AccessError, UserError)):
                record.unlink()
        with self.assertRaises(ValidationError):
            self.mapping.operation_id = self.other_operation

    def test_restricted_supervisor_configuration(self):
        employee=self.env['hr.employee'].create({'name':'Supervisor selectable employee','company_id':self.company.id})
        selectable=self.as_role('hr.employee','supervisor').name_search('Supervisor selectable employee')
        self.assertIn(employee.id,[row[0] for row in selectable])
        line=self.as_role('gt.gpr.production.line','supervisor').create({'name':'Supervisor line','supervisor_id':employee.id})
        worker=self.as_role('gt.gpr.worker','supervisor').create({'employee_id':employee.id,'production_line_id':line.id,'allowed_operation_ids':[Command.set(self.operation.ids)]})
        self.assertEqual(worker.name,employee.name)
        self.assertTrue(worker.with_user(self.users['operator']).with_context(allowed_company_ids=[self.company.id])._ensure_production_eligible(self.operation))

    def test_form_defaults_and_domains(self):
        model=self.as_role('gt.gpr.operation','manager')
        with Form(model) as form:
            form.name='Form configured operation'
            self.assertTrue(form.code)
            self.assertTrue(form.barcode)
        operation=form.record
        self.assertEqual(operation.company_id,self.company)
        self.assertEqual(operation.operation_type,'stitching')
        worker_fields=self.as_role('gt.gpr.worker','supervisor').fields_get()
        self.assertIn('company_id',worker_fields['production_line_id']['domain'])
        self.assertIn('company_id',worker_fields['allowed_operation_ids']['domain'])
