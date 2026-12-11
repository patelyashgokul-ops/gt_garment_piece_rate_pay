import json
from time import perf_counter
from pathlib import Path
from odoo import Command
from .production_common import ProductionCase
from ..models.work_entry import WorkEntry


class TestProductionPerformance(ProductionCase):
    def test_representative_volume(self):
        start = perf_counter()
        operations = self.operation
        for i in range(4):
            op = self.env['gt.gpr.operation'].create({'company_id':self.company.id,'name':f'Volume operation {i}','code':f'VOL{i}'})
            self.env['gt.gpr.style.operation'].create({'company_id':self.company.id,'product_id':self.product.id,'operation_id':op.id})
            operations |= op
        self.worker.allowed_operation_ids = [Command.set(operations.ids)]
        bundles = self.as_role('gt.gpr.bundle','supervisor').browse()
        for i in range(100):
            bundles |= self.bundle(opened=True,quantity=10)
        prepared = perf_counter()
        model = self.as_role('gt.gpr.work.entry','operator')
        seed = model.submit_production(self.company.id,self.worker.id,bundles[0].operation_ids[0].id,1,'volume-seed')
        template = seed.copy_data()[0]
        template.update(state='recorded',recorded_at=seed.recorded_at,recorded_by=seed.recorded_by.id)
        fixture_values = []
        for b in bundles:
            for op in b.operation_ids:
                for n in range(10):
                    if b == bundles[0] and op == bundles[0].operation_ids[0] and n == 0:
                        continue
                    fixture_values.append(dict(template,bundle_id=b.id,bundle_operation_id=op.id,
                        operation_id=op.operation_id.id,bundle_reference_snapshot=b.name,
                        operation_name_snapshot=op.operation_name_snapshot,operation_code_snapshot=op.operation_code_snapshot,
                        name=f'VOLUME-{op.id}-{n}',request_token=f'volume-{op.id}-{n}'))
        # Trusted synthetic fixture only; this bypass is never part of production
        # services or RPC. Benchmark dataset loading separately from live scanning.
        super(WorkEntry, model.sudo()).create(fixture_values)
        count = len(fixture_values)+1
        recorded = perf_counter()
        self.env.invalidate_all()
        queries = self.cr.sql_log_count
        totals = bundles.mapped('total_completed_operation_pieces')
        read = perf_counter()
        aggregate_queries = self.cr.sql_log_count-queries
        self.assertEqual(len(bundles),100)
        self.assertEqual(len(bundles.operation_ids),500)
        self.assertEqual(count,5000)
        self.assertEqual(sum(totals),5000)
        sample = bundles[0]
        last = sample.work_entry_ids[0].with_user(self.users['supervisor'])
        last.action_void('Release a slot for measured scan')
        scan_start = perf_counter()
        measured = model.submit_production(self.company.id,self.worker.id,last.bundle_operation_id.id,1,'measured-scan')
        scan_end = perf_counter()
        model.submit_production(self.company.id,self.worker.id,last.bundle_operation_id.id,1,'measured-scan')
        retry_end = perf_counter()
        result = dict(bundles=100,operations=500,entries_before_measurement=count,prepare_seconds=prepared-start,
            fixture_load_seconds=recorded-prepared,fixture_rows_per_second=count/(recorded-prepared),
            aggregate_seconds=read-recorded,aggregate_queries=aggregate_queries,
            scan_seconds=scan_end-scan_start,retry_seconds=retry_end-scan_end,
            strategy='5000 synthetic ORM evidence rows in isolated rollback fixture; live validated scan and retry measured after load; company-wide serialized writes')
        (Path(__file__).resolve().parents[1]/'.test/phase2_performance.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
