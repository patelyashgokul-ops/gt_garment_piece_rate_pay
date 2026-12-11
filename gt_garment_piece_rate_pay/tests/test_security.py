from lxml import etree

from odoo.exceptions import AccessError, UserError
from odoo.service.model import call_kw

from .common import GPRCase


class TestSecurity(GPRCase):
    def _assert_rate_denied(self, role):
        rate=self.approved()
        model=self.as_role('gt.gpr.rate',role)
        for operation in (lambda:model.search([]), lambda:rate.with_user(self.users[role]).read(['name','rate_amount']),
                          lambda:rate.with_user(self.users[role]).export_data(['name','rate_amount']),
                          lambda:call_kw(model,'search_read',[[]],{'fields':['name','rate_amount']}),
                          lambda:model._resolve_rate(self.company,self.worker,self.product,self.operation,self.day)):
            with self.assertRaises(AccessError):
                operation()

    def test_t41_operator_rate_denied(self):
        self._assert_rate_denied('operator')

    def test_t42_supervisor_rate_denied(self):
        self._assert_rate_denied('supervisor')

    def test_t43_payroll_approval_denied(self):
        rate=self.as_role('gt.gpr.rate','payroll').create({'operation_id':self.operation.id,'date_start':'2026-01-01','rate_amount':3,'agreement_reference':'Draft prepared by payroll'})
        self.assertEqual(rate.state,'draft')
        self.assertTrue(rate.read(['rate_amount']))
        with self.assertRaises(AccessError):
            rate.action_approve()
        with self.assertRaises(AccessError):
            rate.write({'state':'approved'})

    def test_t47_restricted_export(self):
        self._assert_rate_denied('quality')
        worker=self.worker.with_user(self.users['operator']).with_context(allowed_company_ids=[self.company.id])
        self.assertEqual(worker.read(['name','barcode'])[0]['name'],self.employee.name)
        for name in ('employee_id','notes'):
            with self.assertRaises(AccessError):
                worker.read([name])
            with self.assertRaises(AccessError):
                worker.export_data([name])
        self.assertTrue(worker.export_data(['name','barcode'])['datas'])
        for role,user in self.users.items():
            self.assertFalse(user.has_group('hr.group_hr_user'))
            with self.assertRaises(AccessError):
                self.employee.with_user(user).with_context(allowed_company_ids=[self.company.id]).read(['private_street'])

    def test_t49_xml_view_contracts(self):
        module='gt_garment_piece_rate_pay'
        configs={'operation':'gt.gpr.operation','production_line':'gt.gpr.production.line',
                 'style_operation':'gt.gpr.style.operation','worker':'gt.gpr.worker','piece_rate':'gt.gpr.rate'}
        for key,model_name in configs.items():
            for role in self.users:
                if key=='piece_rate' and role not in ('payroll','manager'):
                    continue
                model=self.as_role(model_name,role)
                for kind in ('list','form','search'):
                    view=self.env.ref(f'{module}.view_{key}_{kind}')
                    result=model.get_view(view_id=view.id,view_type=kind)
                    arch=etree.fromstring(result['arch'])
                    self.assertEqual(arch.tag,kind)
                    self.assertFalse(arch.get('editable'))
                    self.assertIn('company_id',result['models'][model_name])
                fields=model.fields_get()
                self.assertTrue(fields['company_id']['required'])
                if key=='worker' and role in ('operator','quality'):
                    self.assertNotIn('employee_id',fields)
        rate_form=self.as_role('gt.gpr.rate','manager').get_view(view_id=self.env.ref(f'{module}.view_piece_rate_form').id,view_type='form')
        arch=etree.fromstring(rate_form['arch'])
        for name in ('rate_amount','date_start','date_end','operation_id','rate_basis_qty'):
            self.assertEqual(arch.xpath(f'//field[@name="{name}"]')[0].get('readonly'),"state != 'draft'")
        self.assertTrue(arch.xpath('//chatter'))
        self.assertEqual(self.env['gt.gpr.rate'].fields_get(['rate_amount'])['rate_amount']['digits'],(20,6))
        self.assertEqual(self.env['gt.gpr.rate']._fields['currency_id'].comodel_name,'res.currency')

    def test_t50_menus_access(self):
        module='gt_garment_piece_rate_pay'
        for role,user in self.users.items():
            menus=self.env['ir.ui.menu'].with_user(user).with_context(allowed_company_ids=[self.company.id])._visible_menu_ids()
            for key in ('operation','production_line','style_operation','worker'):
                self.assertIn(self.env.ref(f'{module}.menu_{key}').id,menus)
            self.assertEqual(self.env.ref(f'{module}.menu_piece_rate').id in menus,role in ('payroll','manager'))
            operation=self.operation.with_user(user).with_context(allowed_company_ids=[self.company.id])
            if role in ('manager','supervisor'):
                operation.write({'description':f'Edited by {role}'})
            else:
                with self.assertRaises(AccessError):
                    operation.write({'description':'Unauthorized'})
        form=self.as_role('gt.gpr.rate','payroll').get_view(view_id=self.env.ref(f'{module}.view_piece_rate_form').id,view_type='form')
        arch=etree.fromstring(form['arch'])
        self.assertFalse(arch.xpath('//button[@name="action_approve"]'))
        self.assertFalse(arch.xpath('//button[@name="action_retire"]'))

    def test_audit_message_access(self):
        rate=self.approved()
        message=rate.message_ids[0]
        with self.assertRaises(AccessError):
            message.with_user(self.users['operator']).read(['body'])
        self.assertTrue(message.with_user(self.users['payroll']).read(['body']))

    def test_protected_services_not_rpc(self):
        for name in ('_resolve_rate','_calculate_amount','_lock_companies','_latest_recorded_work_date'):
            with self.assertRaises(AccessError):
                call_kw(self.as_role('gt.gpr.rate','manager'),name,[],{})

    def test_import_cannot_approve(self):
        model=self.as_role('gt.gpr.rate','payroll')
        result=model.load(['operation_id/.id','date_start','rate_amount','state','agreement_reference'],
                          [[str(self.operation.id),'2026-01-01','5','approved','Imported reference']])
        self.assertFalse(result['ids'])
        self.assertTrue(result['messages'])
        self.assertFalse(model.search([('agreement_reference','=','Imported reference')]))
