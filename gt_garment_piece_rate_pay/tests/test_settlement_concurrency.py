"""Real concurrent PostgreSQL transactions; only disposable test DBs are used.

Each contender establishes a repeatable-read snapshot before the barrier. A
serialization failure starts a new transaction, matching Odoo's retry boundary.
No workflow catches database errors or commits partial business operations.
"""
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import uuid4
from psycopg2.errors import SerializationFailure
from odoo import api, Command, SUPERUSER_ID
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import config
from ..models.bundle import production_today


@tagged('post_install', '-at_install', 'phase4')
class TestSettlementConcurrency(TransactionCase):
    def race(self, scenario):
        self.assertTrue(self.cr.dbname.startswith('gpr_p1_test_'))
        token = uuid4().hex
        with self.env.registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {'no_reset_password':True})
            company = env['res.company'].create({'name':'Financial race '+token})
            env = env(context={'allowed_company_ids':company.ids,'no_reset_password':True})
            users = {role:new_test_user(env,login='p4_'+token+'_'+role,
                groups='base.group_user,gt_garment_piece_rate_pay.group_'+role,company_id=company.id,
                company_ids=[Command.set(company.ids)]) for role in ('manager','payroll','supervisor')}
            users['manager2']=new_test_user(env,login='p4_'+token+'_manager2',
                groups='base.group_user,gt_garment_piece_rate_pay.group_manager',company_id=company.id,
                company_ids=[Command.set(company.ids)])
            product = env['product.product'].create({'name':'Concurrent garment'})
            operation = env['gt.gpr.operation'].create(dict(name='Concurrent seam',company_id=company.id))
            line = env['gt.gpr.production.line'].create(dict(name='Concurrent line',company_id=company.id))
            employee = env['hr.employee'].create(dict(name='Concurrent worker',company_id=company.id))
            worker = env['gt.gpr.worker'].create(dict(employee_id=employee.id,company_id=company.id,
                production_line_id=line.id,allowed_operation_ids=[Command.set(operation.ids)]))
            env['gt.gpr.style.operation'].create(dict(company_id=company.id,product_id=product.id,operation_id=operation.id))
            manager = env(user=users['manager'].id)
            rate = manager['gt.gpr.rate'].create(dict(company_id=company.id,operation_id=operation.id,date_start='2026-01-01',rate_amount=2.5,agreement_reference='Signed race agreement'))
            rate.action_approve()
            bundle = manager['gt.gpr.bundle'].create(dict(company_id=company.id,product_id=product.id,production_line_id=line.id,quantity=100))
            bundle.action_prepare_operations()
            bundle.action_open()
            entry = manager['gt.gpr.work.entry'].submit_production(company.id,worker.id,bundle.operation_ids.id,100,token)
            manager['gt.gpr.quality.review'].submit_review(entry.id,100,100,0,token+'q')
            earning = manager['gt.gpr.earning.entry'].search([('work_entry_id','=',entry.id)])
            today = str(production_today(manager['gt.gpr.sheet']))
            scope = dict(company_id=company.id,date_start=today,date_end=today,period_type='daily')
            payroll = env(user=users['payroll'].id)
            base = dict(company=company.id,user=users['payroll'].id,scope=scope)
            first = dict(base,action='generate',token=token+'a')
            second = dict(base,action='generate',token=token+'b')
            if scenario == 'same_token':
                second['token']=first['token']
            if scenario == 'supplementary':
                scope['sheet_type'] = 'supplementary'
            sheet = False
            if scenario in ('reservation_release','cancel_approval','duplicate_approval','refresh'):
                sheet = payroll['gt.gpr.sheet'].generate_sheet(scope,token+'initial')
                if scenario in ('cancel_approval','duplicate_approval'):
                    sheet.action_submit(users['supervisor'].id)
                    sheet.review_ids.with_user(users['supervisor']).action_review('Verified production')
                    first = dict(base,user=users['manager'].id,action='approve',sheet=sheet.id)
                    second = dict(first,action='cancel') if scenario == 'cancel_approval' else dict(first)
                    second['user']=users['manager2'].id
                elif scenario == 'reservation_release':
                    first = dict(base,action='cancel',sheet=sheet.id)
                else:
                    first = dict(base,action='refresh',sheet=sheet.id)
                    second = dict(first)
            adjustment_ids = []
            if scenario in ('adjustment','negative_limit','duplicate_correction'):
                for i in range(1 if scenario == 'adjustment' else 2):
                    adjustment = payroll['gt.gpr.adjustment'].create(dict(company_id=company.id,worker_id=worker.id,
                        original_earning_id=earning.id,adjustment_type='historical_earnings_correction',amount=-200 if scenario=='negative_limit' else 20,
                        reason='Authorized calculation correction',calculation_basis='Documented calculation',
                        correction_case_reference=token if scenario=='duplicate_correction' else token+str(i),external_reference='Permitted correction process'))
                    adjustment.action_submit()
                    adjustment_ids.append(adjustment.id)
                first = dict(base,action='adjustment',user=users['manager'].id,adjustment=adjustment_ids[0])
                second = dict(first,adjustment=adjustment_ids[-1])
                second['user']=users['manager2'].id
            if scenario == 'dispute':
                dispute = payroll['gt.gpr.earnings.dispute'].create(dict(company_id=company.id,worker_id=worker.id,
                    earning_entry_id=earning.id,dispute_type='incorrect_earnings_amount',worker_statement='Review amount',description='Calculation review'))
                first = dict(base,user=users['manager'].id,action='dispute',dispute=dispute.id)
                second = dict(first)
            cr.commit()
        root=Path(__file__).resolve().parents[1]
        evidence=root/'.test'
        processes=[]
        try:
            for index,payload in enumerate((first,second)):
                command=[sys.executable,str(evidence/'financial_worker.py'),'--source',str(root.parents[1]/'odoo-20.0'),
                    '--config',config['config'],'--database',self.cr.dbname,'--data',str(evidence/'data'),
                    '--log',str(evidence/f'p4_race_{scenario}_{token}_{index}.log'),'--payload',json.dumps(payload)]
                processes.append(subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8'))
            def ready(process):
                for line in process.stdout:
                    if line.startswith('GPR_READY '): return json.loads(line[10:])
                raise AssertionError('Race contender failed: '+process.stderr.read()[-1500:])
            with ThreadPoolExecutor(2) as pool:
                states=list(pool.map(ready,processes))
            self.assertNotEqual(states[0]['backend'],states[1]['backend'])
            for process in processes:
                process.stdin.write('GO\n')
                process.stdin.flush()
            results=[]
            for process in processes:
                out,err=process.communicate(timeout=180)
                self.assertEqual(process.returncode,0,err[-1500:])
                results.append(json.loads(next(line[11:] for line in out.splitlines() if line.startswith('GPR_RESULT '))))
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        self.assertNotEqual(results[0]['backend'],results[1]['backend'])
        with self.env.registry.cursor() as cr:
            env = api.Environment(cr,users['manager'].id,{'allowed_company_ids':company.ids})
            active = env['gt.gpr.earning.allocation'].search([('company_id','=',company.id),('state','!=','released')])
            self.assertLessEqual(len(active.earning_entry_id),1)
            self.assertEqual(len(active),len(active.earning_entry_id)+len(active.adjustment_id))
            if scenario in ('generate','supplementary'):
                self.assertEqual(sorted(r['status'] for r in results),['ok','rejected'])
                self.assertEqual(len(active),1)
            elif scenario == 'same_token':
                self.assertTrue(all(r['status']=='ok' for r in results))
                self.assertEqual(results[0]['id'],results[1]['id'])
                self.assertEqual(len(active),1)
            elif scenario == 'cancel_approval':
                current=env['gt.gpr.sheet'].browse(sheet.id)
                self.assertIn(current.state,('approved','cancelled'))
                self.assertEqual(len(active),1 if current.state=='approved' else 0)
                self.assertEqual(sorted(r['status'] for r in results),['ok','rejected'])
            elif scenario in ('negative_limit','duplicate_correction'):
                approved=env['gt.gpr.adjustment'].browse(adjustment_ids).filtered(lambda a:a.state=='approved')
                self.assertEqual(len(approved),1)
            elif scenario == 'duplicate_approval':
                self.assertEqual(env['gt.gpr.sheet'].browse(sheet.id).state,'approved')
                self.assertTrue(all(r['status']=='ok' for r in results))
                self.assertEqual(results[0]['approved_by'],results[1]['approved_by'])
                self.assertEqual(results[0]['approved_at'],results[1]['approved_at'])
            elif scenario == 'adjustment':
                self.assertEqual(env['gt.gpr.adjustment'].browse(adjustment_ids).state,'approved')
                self.assertEqual(results[0]['approved_by'],results[1]['approved_by'])
                self.assertEqual(results[0]['approved_at'],results[1]['approved_at'])
            elif scenario == 'dispute':
                self.assertEqual(sorted(r['status'] for r in results),['ok','rejected'])
        (Path(__file__).resolve().parents[1]/'.test'/f'p4_concurrency_{scenario}.json').write_text(json.dumps(dict(scenario=scenario,results=results),indent=2))

    def test_CC01_generation(self): self.race('generate')
    def test_CC02_reservation_release(self): self.race('reservation_release')
    def test_CC03_cancellation_approval(self): self.race('cancel_approval')
    def test_CC04_duplicate_approval(self): self.race('duplicate_approval')
    def test_CC05_adjustment_approval(self): self.race('adjustment')
    def test_CC06_negative_limit(self): self.race('negative_limit')
    def test_CC07_refresh(self): self.race('refresh')
    def test_CC08_supplementary(self): self.race('supplementary')
    def test_CC09_dispute_resolution(self): self.race('dispute')
    def test_concurrent_duplicate_correction(self): self.race('duplicate_correction')
    def test_concurrent_generation_idempotency(self): self.race('same_token')
