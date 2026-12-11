"""Synthetic valid bulk fixtures; timed operations use public business workflows.

Bulk fixture generation intentionally bypasses public recording to avoid timing
fixture setup as workflow throughput. Records reconcile before measurements.
"""
import json
from pathlib import Path
from time import perf_counter
from uuid import uuid4
from odoo import fields, models
from .quality_common import QualityCase


class TestQualityPerformance(QualityCase):
    def test_representative_volume(self):
        start=perf_counter()
        rate=self.approved(date_end=False,rate_amount=3)
        b=self.bundle(opened=True,quantity=50000)
        template=self.submit(b,10).with_user(self.users['manager'])
        ordinary=[key for key,f in template._fields.items() if f.store and not f.compute and f.type not in ('one2many','many2many') and key not in ('id','create_uid','create_date','write_uid','write_date')]
        base={key:(template[key].id if template._fields[key].type=='many2one' else template[key]) for key in ordinary}
        values=[dict(base,name='VOLUME-P/'+uuid4().hex,request_token=uuid4().hex) for _ in range(4999)]
        entries=template|models.Model.create(self.env['gt.gpr.work.entry'],values).with_user(self.users['manager'])
        snapshot=template.rate_snapshot_ids
        sbase={key:(snapshot[key].id if snapshot._fields[key].type=='many2one' else snapshot[key]) for key,f in snapshot._fields.items() if f.store and not f.compute and f.type not in ('one2many','many2many') and key not in ('id','create_uid','create_date','write_uid','write_date')}
        self.env['gt.gpr.rate.snapshot']._generate([dict(sbase,name='VOLUME-S/'+uuid4().hex,work_entry_id=e.id) for e in entries[1:3000]])
        now=fields.Datetime.now();actor=self.users['quality'].id
        review_values=[]
        for e in entries:
            for _attempt in range(2):
                review_values.append(dict(name='VOLUME-Q/'+uuid4().hex,company_id=self.company.id,work_entry_id=e.id,bundle_id=b.id,bundle_operation_id=b.operation_ids.id,worker_id=self.worker.id,product_id=self.product.id,operation_id=self.operation.id,production_line_id=self.line.id,work_date=e.work_date,inspection_date=e.work_date,inspected_quantity=5,accepted_quantity=4,rejected_quantity=1,rejection_reason_id=self.reason.id,reviewed_by=actor,reviewed_at=now,confirmed_by=actor,confirmed_at=now,request_token=uuid4().hex,state='confirmed'))
        for values in review_values:
            values['acceptance_date'] = values['inspection_date']
        reviews=self.env['gt.gpr.quality.review'].with_context(tracking_disable=True)._generate(review_values)
        recoveries=self.env['gt.gpr.rework'].with_context(tracking_disable=True)._generate([dict(name='VOLUME-R/'+uuid4().hex,company_id=self.company.id,work_entry_id=e.id,source_quality_review_id=reviews[2*i].id,bundle_id=b.id,bundle_operation_id=b.operation_ids.id,original_worker_id=self.worker.id,rework_worker_id=self.worker.id,product_id=self.product.id,operation_id=self.operation.id,production_line_id=self.line.id,requested_quantity=1,completed_quantity=1,accepted_quantity=1,rejected_quantity=0,requested_at=now,requested_by=self.users['supervisor'].id,rework_work_date=e.work_date,work_date=e.work_date,completed_at=now,completed_by=self.users['supervisor'].id,inspected_at=now,inspected_by=actor,reason_id=self.reason.id,compensation_review_required=False,state='inspected') for i,e in enumerate(entries[:2000])])
        # Trusted bulk history fixture captures the same original business date.
        recoveries._transition({'acceptance_date': template.work_date})
        snapshots=self.env['gt.gpr.rate.snapshot'].search([('work_entry_id','in',entries.ids)])
        by_entry={s.work_entry_id.id:s for s in snapshots}
        earning_values=[]
        for i,e in enumerate(entries[:3000]):
            for j,event in enumerate(reviews[2*i:2*i+2]):
                vals=dict(name='VOLUME-E/'+uuid4().hex,company_id=self.company.id,currency_id=self.company.currency_id.id,worker_id=self.worker.id,work_entry_id=e.id,bundle_id=b.id,bundle_operation_id=b.operation_ids.id,product_id=self.product.id,operation_id=self.operation.id,production_line_id=self.line.id,rate_snapshot_id=by_entry[e.id].id,rate_id=rate.id,source_quality_review_id=event.id,source_type='initial_acceptance',source_event_key=f'{event._name}:{event.id}',event_sequence=j+1,work_date=e.work_date,acceptance_date=e.work_date,earning_date=e.work_date,accepted_quantity=4,cumulative_accepted_quantity=4*(j+1),rate_amount_snapshot=3,rate_basis_qty_snapshot=1,unrounded_amount=12,rounding_adjustment=0,amount=12,created_at=now,created_by=actor,state='available')
                earning_values.append(vals)
            if i<2000:
                event=recoveries[i]
                earning_values.append(dict(vals,name='VOLUME-E/'+uuid4().hex,source_quality_review_id=False,source_rework_id=event.id,source_type='rework_recovery',source_event_key=f'{event._name}:{event.id}',event_sequence=3,accepted_quantity=1,cumulative_accepted_quantity=9,unrounded_amount=3,amount=3))
        self.env['gt.gpr.earning.entry']._generate(earning_values)
        for e in entries[3000:3020]:
            self.env['gt.gpr.exception']._raise_condition(e,'historical_rate_resolution_required','Synthetic unresolved historical production: manager evidence required.')
        self.env.flush_all();self.env.invalidate_all()
        self.assertEqual(len(entries),5000);self.assertEqual(len(reviews),10000);self.assertEqual(len(recoveries),2000);self.assertEqual(len(earning_values),8000)
        setup=perf_counter()-start;observations={}
        def measure(name,operation):
            t=perf_counter();result=operation();observations[name]=round(perf_counter()-t,6);return result
        service=self.as_role('gt.gpr.earning.entry','payroll')
        measure('ledger_search',lambda:service.search_read([('company_id','=',self.company.id)],['name','amount','worker_id'],limit=80))
        groups=measure('worker_aggregation',lambda:service._read_group([('company_id','=',self.company.id)],['worker_id','currency_id'],['amount:sum']))
        self.assertAlmostEqual(groups[0][2],78000)
        # Add one real workflow sample after the bulk dataset exists.
        sample=self.submit(self.bundle(opened=True,quantity=100),100).with_user(self.users['manager'])
        q=measure('quality_confirmation',lambda:self.review(sample,80,20))
        r=measure('rework_assignment',lambda:self.assignment(q,10));r.action_complete()
        measure('rework_inspection',lambda:r.with_user(self.users['quality']).action_inspect(10,0))
        unresolved=entries[3000]
        measure('deferred_rate_resolution',lambda:unresolved.action_resolve_rate('Benchmark verified signed historical agreement','VOLUME-2026'))
        self.invariant(sample);self.assertEqual(unresolved.credited_quantity,8)
        report=dict(fixture_creation_seconds=round(setup,3),synthetic_counts=dict(production=5000,quality=10000,rework=2000,earnings=8000,unresolved_exceptions=20),timings_seconds=observations,method='Valid ORM bulk fixture generation; timed public workflow and restricted-user search/aggregation. No performance threshold asserted.')
        (Path(__file__).resolve().parents[1]/'.test/phase3_performance.json').write_text(json.dumps(report,indent=2))
