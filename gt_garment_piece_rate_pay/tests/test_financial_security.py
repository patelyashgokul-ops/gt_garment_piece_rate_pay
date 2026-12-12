from lxml import etree
from odoo import Command
from odoo.tests import Form
from odoo.exceptions import AccessError, ValidationError
from .financial_common import FinancialCase


class TestFinancialSecurity(FinancialCase):
    def test_financial_menus_and_approval_controls(self):
        financial = {'payroll', 'manager'}
        menu_targets = {
            'menu_earnings_sheet': ('gt.gpr.sheet', financial),
            'menu_generate_sheet': ('gt.gpr.sheet.generate.wizard', financial),
            'menu_earnings_adjustment': ('gt.gpr.adjustment', financial),
            'menu_earnings_dispute': ('gt.gpr.earnings.dispute', financial),
            'menu_sheet_review': ('gt.gpr.sheet.review', {'supervisor', 'manager'}),
        }
        for role in ('operator', 'quality', 'supervisor', 'payroll', 'manager'):
            visible = self.as_role('ir.ui.menu', role)._visible_menu_ids()
            for name, (target, roles) in menu_targets.items():
                menu = self.env.ref('gt_garment_piece_rate_pay.' + name)
                self.assertEqual(menu.id in visible, role in roles, (role, name))
                if role in roles:
                    self.assertEqual(menu.action.with_user(self.users[role]).res_model, target)
        for role in financial:
            view = self.as_role('gt.gpr.sheet', role).get_view(view_type='form')
            form = etree.fromstring(view['arch'])
            self.assertEqual(bool(form.xpath("//button[@name='action_open_approval']")), role == 'manager')
            self.assertTrue(form.xpath("//div[@role='status']"))
            wizard = self.as_role('gt.gpr.sheet.generate.wizard', role)
            data = wizard.fields_get(['original_sheet_id', 'worker_ids', 'estimated_total_earnings'])
            self.assertIn('approved', str(data['original_sheet_id']['domain']))
            self.assertIn('company_id', str(data['worker_ids']['domain']))
            self.assertEqual(data['estimated_total_earnings']['currency_field'], 'currency_id')

    def test_SEC01_SEC02_SEC03_model_confidentiality(self):
        self.earning()
        sheet = self.generate()
        for role in ('operator','supervisor','quality'):
            for model in ('gt.gpr.sheet','gt.gpr.sheet.line','gt.gpr.earning.allocation','gt.gpr.adjustment','gt.gpr.earnings.dispute'):
                service = self.as_role(model,role)
                with self.assertRaises(AccessError):
                    service.search([])
            with self.assertRaises(AccessError):
                sheet.with_user(self.users[role]).export_data(['total_earnings'])

    def test_AP02_SEC04_payroll_cannot_approve(self):
        self.earning()
        sheet = self.reviewed(self.generate()).with_user(self.users['payroll'])
        with self.assertRaises(AccessError):
            sheet.action_approve()
        with self.assertRaises(AccessError):
            sheet.with_user(self.users['operator']).action_submit()

    def test_SEC05_SEC06_SEC07_SEC08_forged_writes(self):
        earning = self.earning()
        for model in ('gt.gpr.sheet','gt.gpr.sheet.line','gt.gpr.earning.allocation','gt.gpr.sheet.review'):
            with self.assertRaises(AccessError):
                self.as_role(model,'manager').with_context(gpr_internal=True,default_state='approved',sudo=True).create({})
        with self.assertRaises(AccessError):
            self.adjustment(earning,approved_by=self.users['manager'].id)
        with self.assertRaises(AccessError):
            self.dispute(earning,resolved_at='2026-01-01')
        with self.assertRaises(AccessError):
            earning.write({'allocation_status':'available'})

    def test_SEC_company_isolation(self):
        earning = self.earning()
        sheet = self.generate()
        adjustment = self.adjustment(earning)
        dispute = self.dispute(earning)
        other = sheet.with_user(self.other_manager).with_context(allowed_company_ids=self.other_company.ids)
        with self.assertRaises(AccessError):
            other.read(['total_earnings'])
        with self.assertRaises(AccessError):
            other.action_approve()
        with self.assertRaises(AccessError):
            self.generate(company_id=self.other_company.id)
        for record in (adjustment, dispute, sheet.allocation_ids):
            with self.assertRaises(AccessError):
                record.with_user(self.other_manager).with_context(allowed_company_ids=self.other_company.ids).read(['name'])
        other_worker = self.env['gt.gpr.worker'].create(dict(company_id=self.other_company.id,employee_id=self.other_employee.id))
        with self.assertRaises((AccessError,ValidationError)):
            self.generate(worker_ids=other_worker.ids)

    def test_SEC18_confidential_aggregation(self):
        self.earning()
        self.generate()
        for role in ('operator','supervisor','quality'):
            for model, field in (('gt.gpr.sheet','total_earnings'),('gt.gpr.adjustment','amount'),('gt.gpr.earning.allocation','amount_snapshot')):
                with self.assertRaises(AccessError):
                    self.as_role(model,role)._read_group([],aggregates=[field+':sum'])
        with self.assertRaises(AccessError):
            self.as_role('gt.gpr.rate','supervisor').search([])

    def test_SEC_attachment_confidentiality(self):
        earning = self.earning()
        adjustment = self.adjustment(earning)
        attachment = self.as_role('ir.attachment','payroll').create(dict(name='Private compensation basis',raw=b'financial evidence',res_model=adjustment._name,res_id=adjustment.id))
        adjustment.write({'evidence_attachment_ids':[Command.link(attachment.id)]})
        for role in ('operator','supervisor','quality'):
            with self.assertRaises(AccessError):
                attachment.with_user(self.users[role]).read(['raw'])
        with self.assertRaises(AccessError):
            attachment.write({'public':True})
        with self.assertRaises(AccessError):
            attachment.write({'res_model':'gt.gpr.sheet','res_id':1})
        with self.assertRaises(AccessError):
            adjustment.message_subscribe(self.users['supervisor'].partner_id.ids)
        with self.assertRaises(AccessError):
            adjustment.message_post(body='Confidential',partner_ids=self.users['supervisor'].partner_id.ids)

    def test_backend_ui_contracts(self):
        for model in ('gt.gpr.sheet','gt.gpr.adjustment','gt.gpr.earnings.dispute'):
            service=self.as_role(model,'payroll')
            for kind in ('list','form','search'):
                self.assertIn('<'+kind,service.get_view(view_type=kind)['arch'])
            metadata=service.fields_get(['company_id','currency_id'])
            self.assertTrue(metadata['company_id']['required'])
        metadata=self.as_role('gt.gpr.sheet','payroll').fields_get(['total_earnings','currency_id'])
        self.assertEqual(metadata['total_earnings']['type'],'monetary')
        self.assertEqual(metadata['total_earnings']['currency_field'],'currency_id')
        model=self.env.ref('gt_garment_piece_rate_pay.action_sheet_review').res_model
        self.assertEqual(model,'gt.gpr.sheet.review')

    def test_ledger_views_show_authoritative_allocation_status(self):
        ledger=self.as_role('gt.gpr.earning.entry','payroll')
        for kind in ('list','form'):
            arch=ledger.get_view(view_type=kind)['arch']
            self.assertIn('name="allocation_status"',arch)
            self.assertNotIn('name="state"',arch)
            self.assertIn('name="current_sheet_id"',arch)
            self.assertIn('name="approved_sheet_id"',arch)

    def test_backend_adjustment_form_defaults_and_save(self):
        earning = self.earning()
        with Form(self.as_role('gt.gpr.adjustment','payroll')) as form:
            form.worker_id = self.worker
            form.adjustment_type = 'additional_piece_earnings'
            form.original_earning_id = earning
            form.amount = 12
            form.reason = 'Signed additional entitlement'
            form.calculation_basis = 'Approved work agreement'
            form.correction_case_reference = 'FORM-CASE'
        self.assertEqual(form.record.state,'draft')
        self.assertEqual(form.record.currency_id,self.company.currency_id)

    def test_backend_dispute_form_defaults_and_save(self):
        with Form(self.as_role('gt.gpr.earnings.dispute','payroll')) as form:
            form.worker_id = self.worker
            form.dispute_type = 'other'
            form.worker_statement = 'Please investigate missing credit'
            form.description = 'Documented worker report'
        self.assertEqual(form.record.state,'open')
        self.assertEqual(form.record.reported_by,self.users['payroll'])

    def test_wizard_forged_target(self):
        self.earning()
        sheet=self.generate()
        with self.assertRaises((AccessError,ValidationError)), self.cr.savepoint():
            wizard=self.as_role('gt.gpr.sheet.cancel.wizard','payroll').create(dict(sheet_id=sheet.id,company_id=self.other_company.id,cancellation_reason='Forged company'))
            wizard.action_cancel()
