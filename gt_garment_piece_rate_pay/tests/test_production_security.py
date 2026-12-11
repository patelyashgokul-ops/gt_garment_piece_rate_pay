from pathlib import Path
from freezegun import freeze_time
from lxml import etree
from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.service.model import call_kw
from .production_common import ProductionCase


class TestProductionSecurity(ProductionCase):
    def test_SEC01_direct_create(self):
        for role in self.users:
            with self.assertRaises(AccessError): self.as_role('gt.gpr.work.entry',role).create({})

    def test_SEC02_write(self):
        e = self.submit(self.bundle(opened=True))
        for role in self.users:
            with self.assertRaises(AccessError): e.with_user(self.users[role]).write({'notes':'Forged'})

    def test_SEC03_void(self):
        with self.assertRaises(AccessError): self.submit(self.bundle(opened=True)).action_void('Attempt')

    def test_SEC04_quality_submit(self):
        with self.assertRaises(AccessError): self.submit(self.bundle(opened=True),role='quality')

    def test_SEC05_payroll_submit(self):
        with self.assertRaises(AccessError): self.submit(self.bundle(opened=True),role='payroll')

    def test_SEC06_rate_confidentiality(self):
        self.rate()
        for role in ('operator','supervisor','quality'):
            with self.assertRaises(AccessError): self.as_role('gt.gpr.rate',role).search_read([],['rate_amount'])
            # Phase 3 adds financial fields to the model, restricted at field
            # level. Verify the actual operational user's metadata contract.
            visible = self.as_role('gt.gpr.work.entry', role).fields_get()
            self.assertFalse(any('rate_amount' in name or 'earning' in name for name in visible))

    def test_SEC07_search_isolation(self):
        b = self.bundle(opened=True)
        self.submit(b)
        for model in ('gt.gpr.bundle','gt.gpr.bundle.operation','gt.gpr.work.entry'):
            other = self.env[model].with_user(self.other_manager).with_context(allowed_company_ids=[self.other_company.id])
            self.assertFalse(other.search([('company_id','=',self.company.id)]))

    def test_SEC08_company_forgery(self):
        b = self.bundle(opened=True)
        with self.assertRaises(AccessError): self.as_role('gt.gpr.work.entry','operator').submit_production(self.other_company.id,self.worker.id,b.operation_ids.id,1,'forged')

    def test_SEC09_wizard_owner(self):
        w = self.station(self.bundle(opened=True))
        with self.assertRaises(AccessError): w.with_user(self.users['supervisor']).action_validate()

    def test_SEC10_report_isolation(self):
        b = self.bundle()
        report = self.env['report.gt_garment_piece_rate_pay.bundle_ticket']
        with self.assertRaises(AccessError): report.with_user(self.other_manager).with_context(allowed_company_ids=[self.other_company.id])._get_report_values(b.ids)
        with self.assertRaises(AccessError): report.with_user(self.users['operator'])._get_report_values(b.ids)

    def test_SEC11_actor_timestamp(self):
        b = self.bundle(opened=True)
        model = self.as_role('gt.gpr.work.entry','operator').with_context(default_recorded_by=self.users['manager'].id,default_recorded_at='2000-01-01',default_voided_by=self.users['manager'].id)
        e = model.submit_production(self.company.id,self.worker.id,b.operation_ids.id,1,'actor-injection')
        self.assertEqual(e.recorded_by,self.users['operator'])
        self.assertNotEqual(str(e.recorded_at),'2000-01-01 00:00:00')
        self.assertFalse(e.voided_by)

    def test_SEC12_context_and_rpc(self):
        for method in ('_lifecycle','_freeze_snapshots','_check_void_eligible'):
            model = {'_lifecycle':'gt.gpr.bundle','_freeze_snapshots':'gt.gpr.bundle.operation','_check_void_eligible':'gt.gpr.work.entry'}[method]
            with self.assertRaises(AccessError): call_kw(self.as_role(model,'operator'),method,[],{})
        with self.assertRaises(AccessError): self.as_role('gt.gpr.work.entry','operator').with_context(internal=True,sudo=True).create({'state':'recorded'})

    def test_multicompany_session_switch(self):
        self.users['manager'].company_ids = [Command.set([self.company.id,self.other_company.id])]
        b = self.bundle(opened=True)
        station = self.station(b,role='manager')
        station.action_validate()
        switched = station.with_context(allowed_company_ids=[self.other_company.id,self.company.id])
        with self.assertRaises(AccessError): switched.action_submit()
        switched.action_reset()
        self.assertEqual(switched.company_id.id,self.other_company.id)
        self.assertFalse(switched.worker_id)
        self.assertFalse(switched.bundle_id)

    def test_multicompany_bulk_draft_configuration(self):
        self.users['manager'].company_ids = [Command.set([self.company.id, self.other_company.id])]
        context = {'allowed_company_ids': [self.company.id, self.other_company.id]}
        line_b = self.env['gt.gpr.production.line'].create({'name': 'Bulk Line B', 'company_id': self.other_company.id})
        mapping_b = self.env['gt.gpr.style.operation'].create({'company_id': self.other_company.id,
            'product_id': self.other_product.id, 'operation_id': self.other_operation.id})
        model = self.env['gt.gpr.bundle'].with_user(self.users['manager']).with_context(**context)
        # Deliberately reverse company order, as a CSV import/RPC batch may do.
        bundles = model.create([
            {'company_id': self.other_company.id, 'product_id': self.other_product.id, 'production_line_id': line_b.id, 'quantity': 10},
            {'company_id': self.company.id, 'product_id': self.product.id, 'production_line_id': self.line.id, 'quantity': 20}])
        operations = self.env['gt.gpr.bundle.operation'].with_user(self.users['manager']).with_context(**context).create([
            {'bundle_id': bundles[0].id, 'source_style_operation_id': mapping_b.id},
            {'bundle_id': bundles[1].id, 'source_style_operation_id': self.mapping.id}])
        self.assertEqual(operations.mapped('planned_quantity'), [10, 20])
        self.assertEqual(operations[0].company_id.id, self.other_company.id)
        self.assertEqual(operations[1].company_id.id, self.company.id)
        bundles.action_open()
        self.assertEqual(bundles.mapped('state'), ['open', 'open'])

    def test_audit_defaults_cannot_open_bundle(self):
        b = self.as_role('gt.gpr.bundle','supervisor').with_context(default_state='closed',default_opened_by=self.users['manager'].id,default_opened_at='2000-01-01').create({'company_id':self.company.id,'product_id':self.product.id,'production_line_id':self.line.id,'quantity':10})
        self.assertEqual(b.state,'draft')
        self.assertFalse(b.opened_by)
        self.assertFalse(b.opened_at)

    def test_employee_and_operation_eligibility(self):
        b = self.bundle(opened=True)
        self.employee.active = False
        with self.assertRaises(ValidationError): self.submit(b)
        self.employee.active = True
        self.operation.active = False
        with self.assertRaises(ValidationError): self.submit(b)

    def test_authorized_manual_submission(self):
        b = self.bundle(opened=True)
        with self.assertRaises(AccessError): self.submit(b,submission_method='authorized_manual_entry')
        e = self.submit(b,role='supervisor',submission_method='authorized_manual_entry')
        self.assertEqual(e.submission_method,'authorized_manual_entry')

    def test_timezone_context_cannot_backdate(self):
        self.users['operator'].tz = 'Asia/Calcutta'
        with freeze_time('2026-12-11 23:30:00'):
            b = self.bundle(opened=True,production_date='2026-12-11')
            model = self.as_role('gt.gpr.work.entry','operator').with_context(tz='UTC')
            e = model.submit_production(self.company.id,self.worker.id,b.operation_ids.id,1,'business-date')
            self.assertEqual(str(e.work_date),'2026-12-12')
            with self.assertRaises(AccessError): model.submit_production(self.company.id,self.worker.id,b.operation_ids.id,1,'forged-timezone',work_date='2026-12-11')

    def test_R08_backend_ui_contracts(self):
        prefix = 'gt_garment_piece_rate_pay.'
        for role in self.users:
            for key,model in [('bundle','gt.gpr.bundle'),('bundle_operation','gt.gpr.bundle.operation'),('work_entry','gt.gpr.work.entry')]:
                for kind in ('list','form','search'):
                    result = self.as_role(model,role).get_view(view_id=self.env.ref(prefix+f'view_{key}_{kind}').id,view_type=kind)
                    arch = etree.fromstring(result['arch'])
                    self.assertEqual(arch.tag,kind)
            menus = self.env['ir.ui.menu'].with_user(self.users[role]).with_context(allowed_company_ids=[self.company.id])._visible_menu_ids()
            for key in ('bundle','work_entry'):
                self.assertIn(self.env.ref(prefix+'menu_'+key).id,menus)
            self.assertEqual(self.env.ref(prefix+'menu_scan_station').id in menus,role in ('operator','supervisor','manager'))
            arch = etree.fromstring(self.as_role('gt.gpr.bundle',role).get_view(view_id=self.env.ref(prefix+'view_bundle_form').id,view_type='form')['arch'])
            if role not in ('supervisor','manager'):
                self.assertFalse(arch.xpath('//button[@name="action_open"]'))
        for role in ('operator','supervisor','manager'):
            self.as_role('gt.gpr.scan.wizard',role).get_view(view_id=self.env.ref(prefix+'view_scan_station_form').id,view_type='form')

    def test_R01_R04_report_pdf(self):
        b = self.bundle()
        ref = 'gt_garment_piece_rate_pay.action_bundle_ticket'
        reports = self.env['ir.actions.report'].with_user(self.users['supervisor']).with_context(allowed_company_ids=[self.company.id])
        html, _ = reports._render_qweb_html(ref,b.ids)
        text = html.decode()
        self.assertIn(b.name,text)
        self.assertIn(b.barcode,text)
        self.assertIn(self.product.name,text)
        self.assertIn('100',text)
        self.assertNotIn('rate_amount',text)
        png = reports.barcode('Code128',b.barcode,width=600,height=90)
        self.assertTrue(png.startswith(b'\x89PNG'))
        # Force actual PDF generation even under Odoo's test-mode HTML shortcut.
        pdf, kind = reports.with_context(force_report_rendering=True)._render_qweb_pdf(ref,b.ids)
        self.assertEqual(kind,'pdf')
        self.assertTrue(pdf.startswith(b'%PDF'))
        evidence = Path(__file__).resolve().parents[1]/'.test'
        (evidence/'phase2_bundle_ticket.pdf').write_bytes(pdf)
        (evidence/'phase2_bundle_ticket.html').write_bytes(html)
        (evidence/'phase2_bundle_barcode.png').write_bytes(png)
