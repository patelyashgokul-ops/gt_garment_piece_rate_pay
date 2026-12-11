import json
import subprocess
import sys
from pathlib import Path
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from odoo import api, Command, SUPERUSER_ID
from odoo.tests import TransactionCase, tagged, new_test_user
from odoo.tools import config


@tagged('post_install','-at_install')
class TestProductionConcurrency(TransactionCase):
    def _race(self, scenario):
        self.assertTrue(self.cr.dbname.startswith('gpr_p1_test_'))
        token = uuid4().hex
        with self.env.registry.cursor() as cr:
            env = api.Environment(cr,SUPERUSER_ID,{'no_reset_password':True})
            company = env['res.company'].create({'name':'Production race '+token})
            env = env(context={'allowed_company_ids':company.ids,'no_reset_password':True})
            user = new_test_user(env,login='p2race_'+token,groups='base.group_user,gt_garment_piece_rate_pay.group_manager',company_id=company.id,company_ids=[Command.set(company.ids)])
            product = env['product.product'].create({'name':'Race garment'})
            operation = env['gt.gpr.operation'].create({'name':'Race operation','company_id':company.id})
            line = env['gt.gpr.production.line'].create({'name':'Race line','company_id':company.id})
            employee = env['hr.employee'].create({'name':'Race employee','company_id':company.id})
            worker = env['gt.gpr.worker'].create({'employee_id':employee.id,'company_id':company.id,'production_line_id':line.id,'allowed_operation_ids':[Command.set(operation.ids)]})
            env['gt.gpr.style.operation'].create({'company_id':company.id,'product_id':product.id,'operation_id':operation.id})
            b = env['gt.gpr.bundle'].with_user(user).create({'company_id':company.id,'product_id':product.id,'production_line_id':line.id,'quantity':10})
            b.action_prepare_operations()
            b.action_open()
            base = dict(user=user.id,company=company.id,bundle=b.id,op=b.operation_ids.id,worker=worker.id,action='submit')
            a = dict(base,qty=4,token=token+'a')
            z = dict(base,qty=5,token=token+'b')
            if scenario == 'exceed':
                a['qty'],z['qty'] = 8,7
            elif scenario == 'duplicate':
                z = dict(a)
            elif scenario == 'close':
                env['gt.gpr.work.entry'].with_user(user).submit_production(company.id,worker.id,b.operation_ids.id,8,token+'seed')
                a['qty'] = 2
                z = dict(base,action='close')
            elif scenario == 'void':
                e = env['gt.gpr.work.entry'].with_user(user).submit_production(company.id,worker.id,b.operation_ids.id,8,token+'seed')
                a['qty'] = 7
                z = dict(base,action='void',entry=e.id)
            cr.commit()
        root = Path(__file__).resolve().parents[1]
        evidence = root/'.test'
        source = root.parents[1]/'odoo-20.0'
        processes = []
        try:
            for index,payload in enumerate((a,z)):
                cmd = [sys.executable,str(evidence/'production_worker.py'),'--source',str(source),'--config',config['config'],'--database',self.cr.dbname,'--data',str(evidence/'data'),'--log',str(evidence/f'p2_race_{scenario}_{token}_{index}.log'),'--payload',json.dumps(payload)]
                processes.append(subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8'))
            def ready(process):
                for line in process.stdout:
                    if line.startswith('GPR_READY '): return json.loads(line[10:])
                raise AssertionError('Worker failed before ready: '+process.stderr.read()[-2000:])
            with ThreadPoolExecutor(2) as pool:
                states = list(pool.map(ready,processes))
            self.assertNotEqual(states[0]['backend'],states[1]['backend'])
            for process in processes:
                process.stdin.write('GO\n')
                process.stdin.flush()
            results = []
            for process in processes:
                out,err = process.communicate(timeout=150)
                self.assertEqual(process.returncode,0,err[-2500:])
                results.append(json.loads(next(line[11:] for line in out.splitlines() if line.startswith('GPR_RESULT '))))
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        with self.env.registry.cursor() as cr:
            env = api.Environment(cr,user.id,{'allowed_company_ids':[company.id]})
            bundle = env['gt.gpr.bundle'].browse(b.id)
            qty = bundle.operation_ids.completed_quantity
            count = len(bundle.work_entry_ids)
            self.assertLessEqual(qty,10)
            if scenario == 'within': self.assertEqual(qty,9)
            elif scenario == 'exceed':
                self.assertIn(qty,(7,8))
                self.assertEqual(count,1)
                self.assertEqual(sorted(r['status'] for r in results),['recorded','rejected'])
            elif scenario == 'duplicate':
                self.assertEqual(qty,4)
                self.assertEqual(count,1)
                self.assertEqual(results[0]['entry'],results[1]['entry'])
            elif scenario == 'close':
                self.assertEqual(qty,10)
                self.assertIn(bundle.state,('open','closed'))
                if bundle.state == 'open': self.assertIn('rejected',[r['status'] for r in results])
            else:
                self.assertIn(qty,(0,7))
                self.assertEqual(bundle.work_entry_ids.filtered(lambda e:e.request_token == token+'seed').state,'void')
            (evidence/f'p2_concurrency_{scenario}.json').write_text(json.dumps(dict(scenario=scenario,snapshots=states,results=results,completed_quantity=qty,entries=count,state=bundle.state),indent=2),encoding='utf-8')

    def test_C01_within_capacity(self): self._race('within')
    def test_C02_exceed_capacity(self): self._race('exceed')
    def test_C03_duplicate(self): self._race('duplicate')
    def test_C04_close_submit(self): self._race('close')
    def test_C05_void_submit(self): self._race('void')
