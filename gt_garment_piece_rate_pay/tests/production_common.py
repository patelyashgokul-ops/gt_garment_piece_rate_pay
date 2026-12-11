from uuid import uuid4
from odoo import fields, Command
from .common import GPRCase


class ProductionCase(GPRCase):
    def bundle(self, opened=False, prepared=True, **values):
        vals = dict(company_id=self.company.id, product_id=self.product.id,
            production_line_id=self.line.id, quantity=100)
        vals.update(values)
        bundle = self.as_role('gt.gpr.bundle', 'supervisor').create(vals)
        if prepared:
            bundle.action_prepare_operations()
        if opened:
            bundle.action_open()
        return bundle

    def submit(self, bundle, qty=10, role='operator', token=None, worker=None, **values):
        return self.as_role('gt.gpr.work.entry',role).submit_production(
            self.company.id, (worker or self.worker).id, bundle.operation_ids[0].id,
            qty, token or uuid4().hex, **values)

    def station(self, bundle, role='operator', **values):
        vals = dict(company_id=self.company.id, worker_barcode=self.worker.barcode,
            bundle_barcode=bundle.barcode, operation_barcode=self.operation.barcode, completed_quantity=10)
        vals.update(values)
        return self.as_role('gt.gpr.scan.wizard',role).create(vals)

    def another_worker(self):
        employee = self.env['hr.employee'].create({'name':'Worker B', 'company_id':self.company.id})
        return self.env['gt.gpr.worker'].create(dict(employee_id=employee.id,company_id=self.company.id,
            production_line_id=self.line.id, allowed_operation_ids=[Command.set(self.operation.ids)]))
