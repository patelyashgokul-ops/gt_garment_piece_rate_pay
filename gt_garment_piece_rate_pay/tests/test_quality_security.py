import base64
from odoo.exceptions import AccessError,ValidationError
from .quality_common import QualityCase


class TestQualitySecurity(QualityCase):
    def test_SEC01_roles(self):
        e=self.production()
        for role in ('operator','supervisor','payroll'):
            with self.assertRaises(AccessError):self.review(e,1,role=role)
        for role in ('operator','supervisor','quality'):
            for model in ('gt.gpr.earning.entry','gt.gpr.rate.snapshot','gt.gpr.rate'):
                record=self.as_role(model,role)
                for action in (lambda:record.search([]),lambda:record.search_read([]),lambda:record._read_group([],aggregates=['__count'])):
                    with self.assertRaises(AccessError):action()

    def test_SEC03_fields_relations(self):
        e=self.production();self.review(e,100)
        for role in ('operator','supervisor','quality'):
            operational=e.with_user(self.users[role])
            for name in ('earning_entry_ids','rate_snapshot_ids','calculated_earnings','exception_ids'):
                with self.assertRaises(AccessError):operational.read([name])
            self.assertNotIn('calculated_earnings',operational.fields_get())

    def test_SEC08_unauthorized_resolution(self):
        e=self.production(rate=False)
        for role in ('operator','supervisor','quality','payroll'):
            with self.assertRaises(AccessError):e.with_user(self.users[role]).action_resolve_rate('Forged authorization')

    def test_SEC09_SEC12_company_isolation(self):
        e=self.production();q=self.review(e,80,20);r=self.assignment(q,10)
        for model in ('gt.gpr.quality.review','gt.gpr.rework','gt.gpr.earning.entry','gt.gpr.rate.snapshot','gt.gpr.exception'):
            records=self.env[model].with_user(self.other_manager).with_context(allowed_company_ids=self.other_company.ids)
            self.assertFalse(records.search([('work_entry_id','=',e.id)]))
        with self.assertRaises(AccessError):q.with_user(self.other_manager).with_context(allowed_company_ids=self.other_company.ids).read(['name'])

    def test_SEC15_attachment_security(self):
        e=self.production();q=self.review(e,100)
        attachments=self.as_role('ir.attachment','quality')
        vals=dict(name='Defect evidence.txt',raw=b'Private inspection evidence',res_model=q._name,res_id=q.id)
        a=attachments.create(vals)
        self.assertFalse(a.public);self.assertEqual(a.company_id,self.company)
        for values in ({'public':True},{'res_id':0},{'access_token':'public-token'},{'raw':b'replaced'}):
            with self.assertRaises(AccessError):a.write(values)
        with self.assertRaises(AccessError):attachments.create(dict(vals,public=True))
        with self.assertRaises(AccessError):a.with_user(self.other_manager).with_context(allowed_company_ids=self.other_company.ids).read(['raw'])
        financial=self.as_role('ir.attachment','manager').create(dict(vals,res_model='gt.gpr.earning.entry',res_id=self.ledger(e).id))
        with self.assertRaises(AccessError):financial.with_user(self.users['quality']).read(['raw'])

    def test_attachment_context_defaults_cannot_publish_or_forge_source(self):
        e=self.production();q=self.review(e,100)
        attachments=self.as_role('ir.attachment','quality')
        values=dict(name='Private context evidence.txt',raw=b'Private evidence',res_model=q._name,res_id=q.id)
        for context in ({'default_public':True},{'default_access_token':'forged-public-token'}):
            with self.assertRaises(AccessError):attachments.with_context(**context).create(values)
        private=attachments.with_context(default_res_model=q._name,default_res_id=q.id).create(dict(name='Authorized contextual evidence',raw=b'Private source defaults'))
        self.assertFalse(private.public);self.assertFalse(private.access_token)
        self.assertEqual((private.res_model,private.res_id),(q._name,q.id))
        with self.assertRaises(AccessError):attachments.with_context(default_res_model='gt.gpr.earning.entry',default_res_id=self.ledger(e).id,default_public=True).create(dict(name='Forged financial source',raw=b'Forbidden'))

    def test_chatter_attachments_remain_on_authorized_source(self):
        e=self.production();q=self.review(e,100)
        message=q.with_context(mail_notify_force_send=False).message_post(body='Private inspection evidence',attachments=[('inspection.txt',b'Original evidence')],subtype_xmlid='mail.mt_note')
        attachment=message.attachment_ids
        self.assertEqual(attachment.res_model,q._name);self.assertEqual(attachment.res_id,q.id)
        self.assertFalse(attachment.public);self.assertEqual(attachment.company_id,self.company)
        staged=self.as_role('ir.attachment','quality').create(dict(name='Composer evidence',raw=b'Owned staged evidence',res_model='mail.compose.message',res_id=0))
        staged_message=q.with_context(mail_notify_force_send=False).message_post(body='Authorized staged evidence',attachment_ids=staged.ids,subtype_xmlid='mail.mt_note')
        self.assertEqual(staged_message.attachment_ids,staged)
        self.assertEqual(staged.res_model,q._name);self.assertEqual(staged.res_id,q.id)
        financial=self.as_role('ir.attachment','manager').create(dict(name='Confidential ledger evidence',raw=b'Financial secret',res_model='gt.gpr.earning.entry',res_id=self.ledger(e).id))
        with self.assertRaises(AccessError):q.with_context(mail_notify_force_send=False).message_post(body='Forbidden financial link',attachment_ids=financial.ids,subtype_xmlid='mail.mt_note')
        with self.assertRaises(AccessError):q.with_user(self.users['manager']).with_context(mail_notify_force_send=False).message_post(body='Financial evidence cannot enter an operational thread',attachment_ids=financial.ids,subtype_xmlid='mail.mt_note')
        second=self.review(self.production(rate=False),100)
        with self.assertRaises(AccessError):second.with_context(mail_notify_force_send=False).message_post(body='Forbidden source change',attachment_ids=attachment.ids,subtype_xmlid='mail.mt_note')
        with self.assertRaises(AccessError):message.write({'res_id':second.id})

    def test_SEC17_context_bypass(self):
        e=self.production()
        for model in ('gt.gpr.earning.entry','gt.gpr.rate.snapshot','gt.gpr.exception'):
            with self.assertRaises(AccessError):self.as_role(model,'manager').with_context(gpr_internal=True,sudo=True,default_state='available').create({})

    def test_SEC07_SEC16_exports_and_payroll_writes(self):
        e=self.production();self.review(e,100);ledger=self.ledger(e)
        with self.assertRaises(AccessError):ledger.with_user(self.users['payroll']).write({'amount':1})
        for role in ('operator','supervisor','quality'):
            with self.assertRaises(AccessError):ledger.with_user(self.users[role]).export_data(['name','amount'])
            self.assertFalse(self.as_role('gt.gpr.exception',role).search([('work_entry_id','=',e.id)]))

    def test_financial_exception_has_no_operational_followers(self):
        e=self.production(rate=False)
        self.assertFalse(e.exception_ids.message_follower_ids)
        with self.assertRaises(AccessError):e.exception_ids.message_subscribe(self.users['operator'].partner_id.ids)

    def test_SEC_multi_company_selection(self):
        from odoo import Command
        manager=self.users['manager']
        manager.company_ids=[Command.link(self.other_company.id)]
        e=self.production();q=self.review(e,80,20)
        enabled=self.env['gt.gpr.quality.review'].with_user(manager).with_context(allowed_company_ids=[self.other_company.id,self.company.id])
        self.assertIn(q,enabled.search([('work_entry_id','=',e.id)]))
        self.assertFalse(enabled.with_context(allowed_company_ids=self.other_company.ids).search([('work_entry_id','=',e.id)]))
        self.assertEqual(e.rate_snapshot_ids.company_id,self.company)

    def test_mixed_currency_totals_rejected(self):
        from odoo import Command
        from ..models.earning_entry import EarningEntry
        e=self.production();self.review(e,100)
        currency=self.env['res.currency'].with_context(active_test=False).search([('id','!=',self.company.currency_id.id)],limit=1)
        self.assertTrue(currency)
        currency.active=True
        self.other_company.currency_id=currency
        line=self.env['gt.gpr.production.line'].create(dict(name='Other line',company_id=self.other_company.id))
        worker=self.env['gt.gpr.worker'].create(dict(employee_id=self.other_employee.id,company_id=self.other_company.id,production_line_id=line.id,allowed_operation_ids=[Command.set(self.other_operation.ids)]))
        self.env['gt.gpr.style.operation'].create(dict(company_id=self.other_company.id,product_id=self.product.id,operation_id=self.other_operation.id))
        other=self.env(context=dict(self.env.context,allowed_company_ids=self.other_company.ids),user=self.other_manager.id)
        rate=other['gt.gpr.rate'].create(dict(company_id=self.other_company.id,operation_id=self.other_operation.id,date_start='2026-01-01',rate_amount=2,agreement_reference='Other currency agreement'));rate.action_approve()
        b=other['gt.gpr.bundle'].create(dict(company_id=self.other_company.id,production_line_id=line.id,product_id=self.product.id,quantity=10));b.action_prepare_operations();b.action_open()
        oe=other['gt.gpr.work.entry'].submit_production(self.other_company.id,worker.id,b.operation_ids.id,10,'currency-total-other')
        other['gt.gpr.quality.review'].submit_review(oe.id,10,10,0,'currency-quality-other')
        self.users['manager'].company_ids=[Command.link(self.other_company.id)]
        ledger=self.env['gt.gpr.earning.entry'].with_user(self.users['manager']).with_context(allowed_company_ids=[self.company.id,self.other_company.id])
        with self.assertRaises(ValidationError):ledger._read_group([],aggregates=['amount:sum'])
        self.assertEqual(len(ledger._read_group([],groupby=['company_id'],aggregates=['amount:sum'])),2)

    def test_wizard_fractional_inputs(self):
        e=self.production()
        for model,values,role in [('gt.gpr.quality.review.wizard',dict(company_id=self.company.id,work_entry_id=e.id,inspected_quantity=1.5,accepted_quantity=1,rejected_quantity=0),'quality'),('gt.gpr.rework.wizard',dict(company_id=self.company.id,requested_quantity=1.5),'supervisor')]:
            with self.assertRaises(ValidationError):self.as_role(model,role).create(values)

    def test_backend_view_contracts(self):
        metadata=self.as_role('gt.gpr.earning.entry','payroll').fields_get(['amount','currency_id'])
        self.assertEqual(metadata['amount']['type'],'monetary')
        self.assertEqual(metadata['amount']['currency_field'],'currency_id')
        models=('gt.gpr.quality.review','gt.gpr.rework','gt.gpr.earning.entry','gt.gpr.exception')
        for model in models:
            role='quality' if model in models[:2] else 'payroll'
            service=self.as_role(model,role)
            for kind in ('list','form','search'):
                result=service.get_view(view_type=kind)
                self.assertIn('<'+kind,result['arch'])
                if role=='quality':self.assertNotIn('rate_amount_snapshot',result['arch'])
        e=self.production();q=e.with_user(self.users['quality'])
        arch=q.get_view(view_type='form')['arch']
        self.assertNotIn('calculated_earnings',arch)
        self.assertIn('pending_quality_quantity',arch)
        bundle_arch=self.as_role('gt.gpr.bundle','quality').get_view(view_type='form')['arch']
        self.assertIn('quality_review_count',bundle_arch)
        self.assertNotIn('action_earning_records',bundle_arch)

    def test_wizard_authoritative_result(self):
        e=self.production()
        w=self.as_role('gt.gpr.quality.review.wizard','quality').create(dict(company_id=self.company.id,work_entry_id=e.id,inspected_quantity=100,accepted_quantity=95,rejected_quantity=5,rejection_reason_id=self.reason.id))
        self.assertEqual(w.pending_quantity,100)
        result=w.action_confirm()
        self.assertEqual(result['res_model'],'gt.gpr.quality.review')
        self.assertEqual(e.accepted_quantity,95)
