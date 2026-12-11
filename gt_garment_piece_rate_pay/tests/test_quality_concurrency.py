import json
import subprocess
import sys
from pathlib import Path
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from odoo import api, Command, SUPERUSER_ID
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import config


class QualityRaceMixin:
    def race(self, scenario):
        self.assertTrue(self.cr.dbname.startswith('gpr_p1_test_'))
        token=uuid4().hex
        with self.env.registry.cursor() as cr:
            env=api.Environment(cr,SUPERUSER_ID,{'no_reset_password':True})
            company=env['res.company'].create({'name':'Quality race '+token})
            env=env(context={'allowed_company_ids':company.ids,'no_reset_password':True})
            user=new_test_user(env,login='p3race_'+token,groups='base.group_user,gt_garment_piece_rate_pay.group_manager',company_id=company.id,company_ids=[Command.set(company.ids)])
            product=env['product.product'].create({'name':'Race garment'})
            operation=env['gt.gpr.operation'].create({'name':'Race seam','company_id':company.id})
            line=env['gt.gpr.production.line'].create({'name':'Race line','company_id':company.id})
            employee=env['hr.employee'].create({'name':'Race worker','company_id':company.id})
            worker=env['gt.gpr.worker'].create(dict(employee_id=employee.id,company_id=company.id,production_line_id=line.id,allowed_operation_ids=[Command.set(operation.ids)]))
            env['gt.gpr.style.operation'].create(dict(company_id=company.id,product_id=product.id,operation_id=operation.id))
            reason=env['gt.gpr.rejection.reason'].with_user(user).create(dict(name='Race seam defect',code='RACE',company_id=company.id))
            if scenario not in ('resolve','snapshot'):
                rate=env['gt.gpr.rate'].with_user(user).create(dict(company_id=company.id,operation_id=operation.id,date_start='2026-01-01',rate_amount=.333333,rate_basis_qty=10,agreement_reference='Race signed agreement'))
                rate.action_approve()
            b=env['gt.gpr.bundle'].with_user(user).create(dict(company_id=company.id,product_id=product.id,production_line_id=line.id,quantity=10))
            b.action_prepare_operations();b.action_open()
            e=env['gt.gpr.work.entry'].with_user(user).submit_production(company.id,worker.id,b.operation_ids.id,10,token+'seed')
            base=dict(user=user.id,company=company.id,entry=e.id,worker=worker.id,action='quality')
            a=dict(base,qty=4,token=token+'a');z=dict(base,qty=5,token=token+'b')
            if scenario=='excess':a['qty'],z['qty']=8,7
            elif scenario=='duplicate':z=dict(a)
            elif scenario.startswith('rework') or scenario=='recovery':
                q=env['gt.gpr.quality.review'].with_user(user).submit_review(e.id,10,0,10,token+'reject',reason.id)
                a=dict(base,action='assign',review=q.id,qty=4);z=dict(a,qty=5)
                if scenario=='rework_excess':a['qty'],z['qty']=8,7
                elif scenario=='rework_void':z=dict(base,action='void')
                elif scenario=='recovery':
                    r=env['gt.gpr.rework'].with_user(user).create(dict(source_quality_review_id=q.id,rework_worker_id=worker.id,requested_quantity=10))
                    r.action_complete();a=dict(base,action='inspect',rework=r.id,qty=10);z=dict(a)
            elif scenario in ('resolve','snapshot'):
                env['gt.gpr.quality.review'].with_user(user).submit_review(e.id,10,10,0,token+'accept')
                rate=env['gt.gpr.rate'].with_user(user).create(dict(company_id=company.id,operation_id=operation.id,date_start='2026-01-01',rate_amount=.333333,rate_basis_qty=10,agreement_reference='Deferred signed agreement'))
                rate.action_approve();a=dict(base,action='resolve');z=dict(a)
            elif scenario=='void':z=dict(base,action='void')
            cr.commit()
        root=Path(__file__).resolve().parents[1];evidence=root/'.test';processes=[]
        try:
            for i,payload in enumerate((a,z)):
                command=[sys.executable,str(evidence/'quality_worker.py'),'--source',str(root.parents[1]/'odoo-20.0'),'--config',config['config'],'--database',self.cr.dbname,'--data',str(evidence/'data'),'--log',str(evidence/f'p3_race_{scenario}_{token}_{i}.log'),'--payload',json.dumps(payload)]
                processes.append(subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8'))
            def ready(process):
                for line in process.stdout:
                    if line.startswith('GPR_READY '):return json.loads(line[10:])
                raise AssertionError('Race worker failed: '+process.stderr.read()[-2000:])
            with ThreadPoolExecutor(2) as pool:states=list(pool.map(ready,processes))
            self.assertNotEqual(states[0]['backend'],states[1]['backend'])
            for process in processes:process.stdin.write('GO\n');process.stdin.flush()
            results=[]
            for process in processes:
                out,err=process.communicate(timeout=150);self.assertEqual(process.returncode,0,err[-2000:])
                results.append(json.loads(next(line[11:] for line in out.splitlines() if line.startswith('GPR_RESULT '))))
        finally:
            for process in processes:
                if process.poll() is None:process.kill();process.wait()
        with self.env.registry.cursor() as cr:
            env=api.Environment(cr,user.id,{'allowed_company_ids':[company.id]})
            e=env['gt.gpr.work.entry'].browse(e.id);ledger=e.earning_entry_ids
            self.assertLessEqual(e.accepted_quantity,e.completed_quantity)
            self.assertLessEqual(e.open_rework_quantity,e.rejected_quantity)
            self.assertLessEqual(sum(ledger.mapped('accepted_quantity')),e.accepted_quantity)
            self.assertEqual(len(ledger.mapped('source_event_key')),len(set(ledger.mapped('source_event_key'))))
            if ledger:
                from odoo.tools.float_utils import float_round
                expected=float_round(sum(ledger.mapped('accepted_quantity'))*.333333/10,precision_rounding=e.rate_snapshot_ids.currency_rounding_snapshot)
                self.assertAlmostEqual(sum(ledger.mapped('amount')),expected)
            if scenario=='within':self.assertEqual(e.accepted_quantity,9)
            elif scenario=='excess':self.assertIn(e.accepted_quantity,(7,8));self.assertEqual(sorted(r['status'] for r in results),['ok','rejected'])
            elif scenario=='duplicate':self.assertEqual(e.accepted_quantity,4);self.assertEqual(len(ledger),1)
            elif scenario=='rework_within':self.assertEqual(e.open_rework_quantity,9)
            elif scenario=='rework_excess':self.assertIn(e.open_rework_quantity,(7,8))
            elif scenario=='recovery':self.assertEqual(e.accepted_quantity,10);self.assertEqual(len(ledger),1)
            elif scenario in ('resolve','snapshot'):
                self.assertEqual(len(e.rate_snapshot_ids),1);self.assertEqual(len(ledger),1);self.assertEqual(sum(ledger.mapped('accepted_quantity')),10)
            elif scenario=='void':
                if e.state=='void':self.assertFalse(ledger);self.assertEqual(e.accepted_quantity,0)
                else:self.assertEqual(e.accepted_quantity,4)
            elif scenario=='rework_void':self.assertEqual(e.state,'recorded')
            (evidence/f'p3_concurrency_{scenario}.json').write_text(json.dumps(dict(scenario=scenario,snapshots=states,results=results,accepted=e.accepted_quantity,rejected=e.rejected_quantity,reserved=e.open_rework_quantity,earnings=len(ledger)),indent=2))


@tagged('post_install','-at_install')
class TestQualityConcurrency(QualityRaceMixin, TransactionCase):
    def test_C01_within(self):self.race('within')
    def test_C02_excess(self):self.race('excess')
    def test_C03_duplicate(self):self.race('duplicate')
    def test_C04_rework_within(self):self.race('rework_within')
    def test_C05_rework_excess(self):self.race('rework_excess')
    def test_C06_recovery(self):self.race('recovery')
    def test_C10_quality_void(self):self.race('void')
    def test_C11_rework_void(self):self.race('rework_void')
