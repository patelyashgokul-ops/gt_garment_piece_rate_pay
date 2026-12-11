from datetime import date

from odoo import Command
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger


@tagged('post_install', '-at_install')
class GPRCase(TransactionCase):
    def setUp(self):
        super().setUp()
        # Constraint rejection is expected in negative tests. Test failures
        # still retain their full tracebacks from the Odoo test logger.
        self.enterContext(mute_logger('odoo.sql_db'))

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env['res.company'].create({'name': 'GPR Company A'})
        cls.other_company = cls.env['res.company'].create({'name': 'GPR Company B'})
        cls.env = cls.env(context=dict(cls.env.context, allowed_company_ids=[cls.company.id, cls.other_company.id], no_reset_password=True))
        cls.users = {}
        for role in ('manager', 'supervisor', 'operator', 'quality', 'payroll'):
            cls.users[role] = new_test_user(cls.env, login=f'gpr_{cls.__name__}_{role}',
                groups=f'base.group_user,base.group_allow_export,gt_garment_piece_rate_pay.group_{role}',
                company_id=cls.company.id, company_ids=[Command.set([cls.company.id])])
        cls.other_manager = new_test_user(cls.env, login=f'gpr_{cls.__name__}_manager_b',
            groups='base.group_user,base.group_allow_export,gt_garment_piece_rate_pay.group_manager',
            company_id=cls.other_company.id, company_ids=[Command.set([cls.other_company.id])])
        cls.employee = cls.env['hr.employee'].create({'name':'Production Worker A', 'company_id':cls.company.id})
        cls.other_employee = cls.env['hr.employee'].create({'name':'Production Worker B', 'company_id':cls.other_company.id})
        cls.operation = cls.env['gt.gpr.operation'].create({'name':'Collar Stitching', 'code':'COLLAR', 'company_id':cls.company.id})
        cls.other_operation = cls.env['gt.gpr.operation'].create({'name':'Packing', 'code':'PACK', 'company_id':cls.other_company.id})
        cls.line = cls.env['gt.gpr.production.line'].create({'name':'Line A', 'code':'A', 'company_id':cls.company.id, 'supervisor_id':cls.employee.id})
        cls.worker = cls.env['gt.gpr.worker'].create({'employee_id':cls.employee.id, 'company_id':cls.company.id,
            'production_line_id':cls.line.id, 'allowed_operation_ids':[Command.set(cls.operation.ids)]})
        cls.product = cls.env['product.product'].create({'name':'Garment SKU Shared', 'company_id':False})
        cls.other_product = cls.env['product.product'].create({'name':'Garment B', 'company_id':cls.other_company.id})
        cls.mapping = cls.env['gt.gpr.style.operation'].create({'company_id':cls.company.id, 'product_id':cls.product.id,
            'operation_id':cls.operation.id, 'production_line_id':cls.line.id})
        cls.day = date(2026, 1, 15)

    def as_role(self, model, role):
        return self.env[model].with_user(self.users[role]).with_context(allowed_company_ids=[self.company.id])

    def rate(self, **values):
        vals = {'company_id':self.company.id, 'operation_id':self.operation.id,
                'date_start':'2026-01-01', 'date_end':'2026-01-31',
                'rate_amount':2.5, 'agreement_reference':'Signed agreement A-01'}
        vals.update(values)
        return self.as_role('gt.gpr.rate','manager').create(vals)

    def approved(self, **values):
        rate = self.rate(**values)
        rate.action_approve()
        return rate

    def resolve(self, day=None):
        return self.as_role('gt.gpr.rate','manager')._resolve_rate(self.company, self.worker,
                self.product, self.operation, day or self.day)
