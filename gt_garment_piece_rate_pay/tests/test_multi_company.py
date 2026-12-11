import threading
import logging
import faulthandler
from pathlib import Path
from uuid import uuid4

from psycopg2.errors import SerializationFailure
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


@tagged('post_install', '-at_install')
class TestConcurrency(TransactionCase):
    def test_t46_concurrent_approval(self):
        """Real committed fixtures and concurrent independent DB transactions.

        All committed records stay in the isolated test DB as concurrency evidence.
        Do not commit the TransactionCase cursor or its ordinary fixtures.
        """
        registry=self.env.registry
        trace_path=Path(__file__).resolve().parents[1]/'.test'/'concurrency_threads.log'
        trace_path.parent.mkdir(exist_ok=True)
        trace_file=self.enterContext(trace_path.open('w',encoding='utf-8'))
        faulthandler.dump_traceback_later(15,file=trace_file)
        self.addCleanup(faulthandler.cancel_dump_traceback_later)
        self.enterContext(mute_logger('odoo.sql_db'))
        self.assertTrue(self.cr.dbname.startswith('gpr_p1_test_'),'Concurrency fixtures require a disposable GPR test database')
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
                {'company_id':company.id,'operation_id':operation.id,'date_start':'2026-01-01','rate_amount':1,'agreement_reference':'Concurrency evidence'} for _ in range(2)])
            ids=rates.ids
            company_id,manager_id=company.id,manager.id
            cr.commit()
        barrier=threading.Barrier(2,timeout=20)
        results=[]
        backends=set()
        result_lock=threading.Lock()
        # Initialize environments on the test thread: Odoo holds its registry
        # construction lock while post-install tests run. Each session still has
        # its own real cursor, connection, transaction and cache; no TestCursor.
        sessions=[]
        for rate_id in ids:
            cr=registry.cursor()
            worker_env=api.Environment(cr,manager_id,{'allowed_company_ids':[company_id]})
            cr.rollback()
            sessions.append((rate_id,cr,worker_env))

        def approve(rate_id, cr, env):
            try:
                for attempt in range(3):
                    try:
                        cr.execute("SET LOCAL lock_timeout = '10s'")
                        cr.execute("SELECT pg_backend_pid(), current_setting('transaction_isolation')")
                        pid,isolation=cr.fetchone()
                        if isolation != 'repeatable read':
                            raise AssertionError(f'Unexpected isolation: {isolation}')
                        if attempt==0:
                            with result_lock:
                                backends.add(pid)
                        rec=env['gt.gpr.rate'].browse(rate_id)
                        # Both transactions establish a snapshot before locking.
                        self.assertEqual(rec.state,'draft')
                        if attempt==0:
                            barrier.wait()
                        rec.action_approve()
                        cr.commit()
                        outcome='approved'
                        break
                    except SerializationFailure:
                        cr.rollback()
                        continue
                    except ValidationError:
                        outcome='overlap_rejected'
                        break
                else:
                    outcome='retry_exhausted'
            except Exception as exc:
                outcome=f'{type(exc).__name__}: {exc}'
            finally:
                cr.close()
            with result_lock:
                results.append(outcome)

        threads=[threading.Thread(target=approve,args=session,daemon=True) for session in sessions]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(45)
        self.assertTrue(all(not t.is_alive() for t in threads),'Approval transactions did not finish')
        self.assertCountEqual(results,['approved','overlap_rejected'])
        self.assertEqual(len(backends),2,'Concurrency must use two independent PostgreSQL connections')
        _logger.info('GPR concurrent approval: two independent PostgreSQL backends; isolation=repeatable read; outcomes=%s',sorted(results))
        with registry.cursor() as cr:
            env=api.Environment(cr,manager_id,{'allowed_company_ids':[company_id]})
            states=env['gt.gpr.rate'].browse(ids).mapped('state')
            self.assertCountEqual(states,['approved','draft'])

