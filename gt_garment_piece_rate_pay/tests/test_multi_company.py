import logging
from pathlib import Path
from uuid import uuid4

from odoo import api, Command, SUPERUSER_ID
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import new_test_user, TransactionCase, tagged
from odoo.tools import mute_logger

from .common import GPRCase

_logger = logging.getLogger(__name__)


class TestMultiCompany(GPRCase):
    def test_t44_search_read_isolation(self):
        rate=self.approved()
        for model,record in (('gt.gpr.operation',self.operation),('gt.gpr.production.line',self.line),('gt.gpr.worker',self.worker),('gt.gpr.style.operation',self.mapping),('gt.gpr.rate',rate)):
            other=self.env[model].with_user(self.other_manager).with_context(allowed_company_ids=[self.other_company.id])
            self.assertNotIn(record.id,other.search([]).ids)
            with self.assertRaises(AccessError):
                other.browse(record.id).read(['display_name'])
            with self.assertRaises(AccessError):
                other.browse(record.id).export_data(['display_name'])
        with self.assertRaises(AccessError):
            self.as_role('gt.gpr.rate','manager')._resolve_rate(self.other_company,self.worker,self.product,self.operation,self.day)

    def test_t45_cross_company_bypass(self):
        model=self.as_role('gt.gpr.operation','manager')
        with self.assertRaises(AccessError):
            model.create({'name':'Forbidden','company_id':self.other_company.id})
        with self.assertRaises(ValidationError):
            self.operation.with_user(self.users['manager']).with_context(allowed_company_ids=[self.company.id]).write({'company_id':self.other_company.id})
        with self.assertRaises(AccessError):
            model.with_context(allowed_company_ids=[self.other_company.id]).create({'name':'Forged context'})
        foreign=self.other_operation.with_user(self.users['manager']).with_context(allowed_company_ids=[self.company.id])
        with self.assertRaises(AccessError):
            foreign.write({'name':'Forbidden edit'})

    def test_shared_product_and_company_codes(self):
        rec=self.env['gt.gpr.operation'].create({'name':'Other company same code','code':self.operation.code,'barcode':self.operation.barcode,'company_id':self.other_company.id})
        self.assertEqual(rec.code,self.operation.code)
        self.assertFalse(self.product.company_id)
        self.assertEqual(self.mapping.product_id,self.product)

    def test_reverse_employee_company_change(self):
        with self.assertRaises(ValidationError):
            self.employee.write({'company_id':self.other_company.id})
        self.worker.active=False
        self.line.active=False
        with self.assertRaises(ValidationError):
            self.employee.write({'company_id':self.other_company.id})
        employee=self.env['hr.employee'].create({'name':'Supervisor without worker profile','company_id':self.company.id})
        self.env['gt.gpr.production.line'].create({'name':'Supervisor-only line','company_id':self.company.id,'supervisor_id':employee.id})
        with self.assertRaises(ValidationError):
            employee.write({'company_id':self.other_company.id})
        unused=self.env['hr.employee'].create({'name':'Unreferenced employee','company_id':self.company.id})
        unused.company_id=self.other_company
        self.assertEqual(unused.company_id,self.other_company)

    def test_reverse_checks_without_rate_read_privilege(self):
        hr_user=new_test_user(self.env,login='gpr_reverse_hr_officer',groups='base.group_user,hr.group_hr_user',
            company_id=self.company.id,company_ids=[Command.set([self.company.id,self.other_company.id])])
        source=self.employee.with_user(hr_user)
        with self.assertRaises(AccessError):
            self.env['gt.gpr.rate'].with_user(hr_user).search([])
        with self.assertRaises(ValidationError):
            source.write({'company_id':self.other_company.id})

    def test_reverse_product_company_change(self):
        for product in (self.product,self.product.product_tmpl_id):
            with self.assertRaises(ValidationError):
                product.write({'company_id':self.other_company.id})
        self.product.product_tmpl_id.company_id=self.company
        self.product.product_tmpl_id.company_id=False
        self.assertFalse(self.product.company_id)
        self.mapping.active=False
        with self.assertRaises(ValidationError):
            self.product.product_tmpl_id.company_id=self.other_company

    def test_reverse_product_rate_scope_without_mapping(self):
        product=self.env['product.product'].create({'name':'Rate-only style','company_id':False})
        self.approved(product_id=product.id)
        with self.assertRaises(ValidationError):
            product.product_tmpl_id.company_id=self.other_company

    def test_reverse_workcenter_company_change(self):
        wc=self.env['mrp.workcenter'].create({'name':'Linked workcenter','company_id':self.company.id})
        self.line.workcenter_id=wc
        with self.assertRaises(ValidationError):
            wc.company_id=self.other_company
        with self.assertRaises(ValidationError):
            wc.resource_id.company_id=self.other_company
        wc.time_efficiency=90
        self.assertEqual(wc.time_efficiency,90)

    def test_delegated_source_reassignment(self):
        with self.assertRaises(ValidationError):
            self.product.write({'product_tmpl_id':self.other_product.product_tmpl_id.id})
        wc=self.env['mrp.workcenter'].create({'name':'Linked resource','company_id':self.company.id})
        foreign=self.env['mrp.workcenter'].create({'name':'Foreign resource','company_id':self.other_company.id})
        self.line.workcenter_id=wc
        with self.assertRaises(ValidationError):
            wc.write({'resource_id':foreign.resource_id.id})


@tagged('post_install', '-at_install')
class TestConcurrency(TransactionCase):
    def test_t46_concurrent_approval(self):
        """Two processes, real ORM transactions and simultaneous stale snapshots."""
        import json
        import subprocess
        import sys
        from concurrent.futures import ThreadPoolExecutor
        from odoo import release
        from odoo.tools import config
        registry=self.env.registry
        self.enterContext(mute_logger('odoo.sql_db'))
        self.assertTrue(self.cr.dbname.startswith('gpr_p1_test_'))
        token=uuid4().hex
        with registry.cursor() as cr:
            cr.execute("SET LOCAL lock_timeout = '10s'")
            env=api.Environment(cr,SUPERUSER_ID,{'no_reset_password':True})
            company=env['res.company'].create({'name':f'GPR concurrency {token}'})
            env=env(context={'allowed_company_ids':[company.id],'no_reset_password':True})
            manager=new_test_user(env,login=f'gpr_concurrency_{token}',
                groups='base.group_user,gt_garment_piece_rate_pay.group_manager',
                company_id=company.id,company_ids=[Command.set(company.ids)])
            operation=env['gt.gpr.operation'].create({'name':'Concurrent operation','company_id':company.id})
            rates=env['gt.gpr.rate'].with_user(manager).create([
                {'company_id':company.id,'operation_id':operation.id,'date_start':'2026-01-01',
                 'rate_amount':1,'agreement_reference':'Concurrency evidence'} for _ in range(2)])
            ids=rates.ids
            company_id,manager_id=company.id,manager.id
            cr.commit()
        evidence=Path(__file__).resolve().parents[1]/'.test'
        evidence.mkdir(exist_ok=True)
        worker=Path(__file__).with_name('concurrency_worker.py')
        processes=[]
        def cleanup(process):
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=10)
        for rate_id in ids:
            cmd=[sys.executable,str(worker),'--source',str(Path(release.__file__).resolve().parents[1]),
                 '--config',config['config'],'--database',self.cr.dbname,'--user',str(manager_id),
                 '--company',str(company_id),'--rate',str(rate_id),'--data',str(evidence/'data'),
                 '--log',str(evidence/f'concurrency_{token}_{rate_id}.log')]
            process=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                     text=True,encoding='utf-8',errors='replace')
            processes.append(process)
            self.addCleanup(cleanup,process)
        def ready(process):
            while line:=process.stdout.readline():
                if line.startswith('GPR_READY '):
                    return json.loads(line.removeprefix('GPR_READY '))
            raise AssertionError('Approval worker exited before its snapshot barrier')
        pool=ThreadPoolExecutor(max_workers=2)
        pending=[pool.submit(ready,p) for p in processes]
        try:
            snapshots=[future.result(timeout=180) for future in pending]
        finally:
            if not all(future.done() for future in pending):
                for process in processes:
                    cleanup(process)
            pool.shutdown(wait=True)
        self.assertEqual(len({s['backend'] for s in snapshots}),2)
        for process in processes:
            process.stdin.write('GO\n')
            process.stdin.flush()
            process.stdin.close()
            process.stdin=None
        results=[]
        for process in processes:
            output,stderr=process.communicate(timeout=60)
            self.assertEqual(process.returncode,0,stderr[-2000:])
            messages=[json.loads(line.removeprefix('GPR_RESULT ')) for line in output.splitlines() if line.startswith('GPR_RESULT ')]
            self.assertEqual(len(messages),1,output[-2000:])
            results.extend(messages)
        self.assertCountEqual([r['status'] for r in results],['approved','overlap_rejected'])
        self.assertGreaterEqual(sum(r['retries'] for r in results),1)
        _logger.info('GPR concurrent approval: two independent PostgreSQL backends; isolation=repeatable read; results=%s',results)
        with registry.cursor() as cr:
            env=api.Environment(cr,manager_id,{'allowed_company_ids':[company_id]})
            self.assertCountEqual(env['gt.gpr.rate'].browse(ids).mapped('state'),['approved','draft'])
