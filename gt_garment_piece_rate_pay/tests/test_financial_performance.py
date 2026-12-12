"""Representative trusted bulk history; timed paths use ordinary-user ORM.

Fixture setup uses private bulk evidence generation, as in Phase 3, with one
confirmed acceptance per ledger source and reconciled bundle/worker quantities.
No fixture timing is presented as public production recording throughput.
"""
import json
import logging
from pathlib import Path
from time import perf_counter
from uuid import uuid4
from odoo import Command, fields, models
from odoo.tests import tagged
from .financial_common import FinancialCase

_logger = logging.getLogger(__name__)


def stored_values(record):
    return {key: record[key].id if field.type == 'many2one' else record[key]
        for key, field in record._fields.items() if field.store and not field.compute
        and field.type not in ('one2many','many2many') and key not in ('id','create_uid','create_date','write_uid','write_date')}


@tagged('phase4_performance')
class TestFinancialPerformance(FinancialCase):
    def test_representative_financial_volume(self):
        started = perf_counter()
        rate = self.approved(date_end=False)
        employees = self.env['hr.employee'].create([dict(name=f'Financial volume worker {i}',company_id=self.company.id) for i in range(299)])
        workers = self.worker | self.env['gt.gpr.worker'].create([dict(employee_id=e.id,company_id=self.company.id,
            production_line_id=self.line.id,allowed_operation_ids=[Command.set(self.operation.ids)]) for e in employees])
        _logger.info('Phase 4 volume fixture: 300 workers ready')
        bundle = self.bundle(opened=True,quantity=25000)
        template = self.submit(bundle,84).with_user(self.users['manager'])
        base = stored_values(template)
        entries = template | models.Model.create(self.env['gt.gpr.work.entry'], [dict(base,
            name='P4-VOLUME-P/'+uuid4().hex,request_token=uuid4().hex,worker_id=w.id,
            completed_quantity=84 if i < 100 else 83) for i,w in enumerate(workers) if i])
        snapshot = template.rate_snapshot_ids
        sbase = stored_values(snapshot)
        snapshots = snapshot | self.env['gt.gpr.rate.snapshot']._generate([dict(sbase,name='P4-VOLUME-S/'+uuid4().hex,
            work_entry_id=e.id,worker_id=e.worker_id.id) for e in entries[1:]])
        by_entry = {s.work_entry_id.id:s for s in snapshots}
        now = fields.Datetime.now()
        today = fields.Date.today()
        quality_values = []
        for e in entries:
            for j in range(e.completed_quantity):
                quality_values.append(dict(name='P4-VOLUME-Q/'+uuid4().hex,company_id=self.company.id,work_entry_id=e.id,
                    bundle_id=bundle.id,bundle_operation_id=bundle.operation_ids.id,worker_id=e.worker_id.id,
                    product_id=self.product.id,operation_id=self.operation.id,production_line_id=self.line.id,
                    work_date=e.work_date,inspection_date=today,acceptance_date=today,inspected_quantity=1,
                    accepted_quantity=1,rejected_quantity=0,reviewed_by=self.users['quality'].id,reviewed_at=now,
                    confirmed_by=self.users['quality'].id,confirmed_at=now,request_token=uuid4().hex,state='confirmed'))
        reviews = self.env['gt.gpr.quality.review'].with_context(tracking_disable=True,mail_create_nolog=True,mail_create_nosubscribe=True)._generate(quality_values)
        _logger.info('Phase 4 volume fixture: 25000 confirmed quality sources ready')
        earning_values = []
        sequences = {}
        for review in reviews:
            e = review.work_entry_id
            sequences[e.id] = sequences.get(e.id,0)+1
            earning_values.append(dict(name='P4-VOLUME-E/'+uuid4().hex,company_id=self.company.id,currency_id=self.company.currency_id.id,
                worker_id=e.worker_id.id,work_entry_id=e.id,bundle_id=bundle.id,bundle_operation_id=bundle.operation_ids.id,
                product_id=self.product.id,operation_id=self.operation.id,production_line_id=self.line.id,
                rate_snapshot_id=by_entry[e.id].id,rate_id=rate.id,source_quality_review_id=review.id,source_type='initial_acceptance',
                source_event_key=f'{review._name}:{review.id}',event_sequence=sequences[e.id],work_date=e.work_date,
                acceptance_date=today,earning_date=today,accepted_quantity=1,cumulative_accepted_quantity=sequences[e.id],
                rate_amount_snapshot=2.5,rate_basis_qty_snapshot=1,unrounded_amount=2.5,rounding_adjustment=0,amount=2.5,
                created_at=now,created_by=self.users['quality'].id,state='available'))
        earnings = self.env['gt.gpr.earning.entry']._generate(earning_values)
        _logger.info('Phase 4 volume fixture: 25000 immutable earnings ready')
        first_by_worker = {}
        for earning in earnings:
            first_by_worker.setdefault(earning.worker_id.id, earning)
        adjustment_values = []
        for i in range(1000):
            w = workers[i % 300]
            adjustment_values.append(dict(name='P4-VOLUME-ADJ/'+uuid4().hex,company_id=self.company.id,currency_id=self.company.currency_id.id,
                worker_id=w.id,adjustment_type='additional_piece_earnings',amount=1,original_earning_id=first_by_worker[w.id].id,
                production_line_id=self.line.id,calculation_basis='Synthetic signed additional entitlement',reason='Volume compensation case',
                correction_case_reference=uuid4().hex,requested_by=self.users['payroll'].id,requested_at=now,
                submitted_by=self.users['payroll'].id,reviewed_by=self.users['manager'].id,reviewed_at=now,
                approved_by=self.users['manager'].id,approved_at=now,adjustment_earning_date=today,state='approved'))
        self.env['gt.gpr.adjustment']._generate(adjustment_values)
        _logger.info('Phase 4 volume fixture: 1000 approved adjustments ready')
        self.env.flush_all()
        self.env.cr.execute('ANALYZE gt_gpr_earning_entry, gt_gpr_earning_allocation, gt_gpr_adjustment, gt_gpr_work_entry, gt_gpr_quality_review')
        for i,w in enumerate(workers[:100]):
            sheet = self.generate(worker_ids=w.ids,include_approved_adjustments=False)
            if i % 2 == 0:
                self.approve(sheet)
            if (i+1) % 20 == 0:
                self.env.flush_all()
                self.env.cr.execute('ANALYZE gt_gpr_earning_allocation, gt_gpr_sheet, gt_gpr_sheet_line')
                _logger.info('Phase 4 volume fixture: %s of 100 historical sheets ready',i+1)
        _logger.info('Phase 4 volume fixture: 100 historical sheets ready')
        for e in entries[:20]:
            self.env['gt.gpr.exception']._raise_condition(e,'quality_decision_dispute','Synthetic operational follow-up; preserve original confirmed evidence')
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual(len(workers),300)
        self.assertEqual(len(earnings),25000)
        self.assertEqual(sum(entries.mapped('accepted_quantity')),25000)
        self.assertEqual(bundle.total_completed_operation_pieces,25000)
        # All fixture rows are uncommitted in this TransactionCase. Autovacuum
        # cannot analyze them from another transaction, so refresh their planner
        # statistics explicitly before measuring the SQL anti-join selectors.
        self.env.flush_all()
        self.env.cr.execute('ANALYZE gt_gpr_earning_entry, gt_gpr_earning_allocation, gt_gpr_adjustment, gt_gpr_sheet, gt_gpr_sheet_line, gt_gpr_work_entry, gt_gpr_quality_review')
        _logger.info('Phase 4 volume fixture: planner statistics refreshed')
        fixture_seconds = perf_counter()-started
        observed = {}
        query_counts = {}

        def measure(name, operation):
            t = perf_counter()
            queries_before = self.env.cr.sql_log_count
            result = operation()
            observed[name] = round(perf_counter()-t,6)
            query_counts[name] = self.env.cr.sql_log_count - queries_before
            _logger.info('Phase 4 measured %s: %.6f seconds',name,observed[name])
            return result

        service = self.as_role('gt.gpr.sheet','payroll')
        preview = measure('earnings_preview',lambda:service.preview(self.scope()))
        sheet = measure('draft_generation',lambda:self.generate())
        self.assertEqual(sheet.total_earnings,preview['estimated_total_earnings'])
        measure('worker_summary_aggregation',lambda:self.as_role('gt.gpr.sheet.line','payroll')._read_group(
            [('sheet_id','=',sheet.id)],['worker_id','currency_id'],['total_earnings:sum']))
        measure('draft_refresh',lambda:sheet.action_refresh())
        sheet.action_submit(self.users['supervisor'].id)
        review = sheet.review_ids.with_user(self.users['supervisor'])
        review.invalidate_recordset()
        measure('supervisor_review_loading',lambda:review.read(['name','operational_review_lines','accepted_operation_quantity']))
        review.action_review('Representative operational evidence reviewed; excluded follow-up remains open')
        measure('manager_approval',lambda:sheet.with_user(self.users['manager']).action_approve('Independently valid credits approved; historical follow-up remains open'))
        measure('adjustment_search',lambda:self.as_role('gt.gpr.adjustment','payroll').search_read([('company_id','=',self.company.id)],['name','amount','state'],limit=80))
        measure('unallocated_earnings_search',lambda:self.as_role('gt.gpr.earning.entry','payroll').search_read(
            [('company_id','=',self.company.id),('allocation_status','=','available')],['name','amount'],limit=80))
        self.assertLess(query_counts['manager_approval'],sheet.earning_entry_count // 2,
            'Approval must not issue an existence query for each earning source')
        report = dict(synthetic_counts=dict(workers=300,earnings=25000,adjustments=1000,existing_sheets=100,
            existing_reserved_sheets=50,existing_approved_sheets=50,unresolved_exceptions=20),
            fixture_creation_seconds=round(fixture_seconds,3),timings_seconds=observed,
            query_counts=query_counts,
            generated_sources=sheet.earning_entry_count,generated_adjustments=sheet.adjustment_count,
            review_read_cache='invalidated before measurement',
            fixture_statistics='ANALYZE after trusted bulk fixture creation; autovacuum cannot see uncommitted TransactionCase rows',
            method='Trusted bulk ORM evidence fixture, reconciled before timing. Timed operations use ordinary users and public workflows in one transaction; no network/browser time or throughput threshold is asserted.')
        (Path(__file__).resolve().parents[1]/'.test/phase4_performance.json').write_text(json.dumps(report,indent=2))
