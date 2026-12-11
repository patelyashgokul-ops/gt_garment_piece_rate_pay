import json
from time import perf_counter
from pathlib import Path
from odoo import Command
from .production_common import ProductionCase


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
        count = 0
        for b in bundles:
            for op in b.operation_ids:
                for n in range(10):
                    model.submit_production(self.company.id,self.worker.id,op.id,1,f'volume-{op.id}-{n}')
                    count += 1
        recorded = perf_counter()
        self.env.invalidate_all()
        queries = self.cr.sql_log_count
        totals = bundles.mapped('total_completed_operation_pieces')
        read = perf_counter()
        self.assertEqual(len(bundles),100)
        self.assertEqual(len(bundles.operation_ids),500)
        self.assertEqual(count,5000)
        self.assertEqual(sum(totals),5000)
        result = dict(bundles=100,operations=500,entries=count,prepare_seconds=prepared-start,
            submission_seconds=recorded-prepared,entries_per_second=count/(recorded-prepared),
            aggregate_seconds=read-recorded,aggregate_queries=self.cr.sql_log_count-queries,
            strategy='Real validated ORM submissions; rollback-isolated fixture; company-wide serialized writes')
        (Path(__file__).resolve().parents[1]/'.test/phase2_performance.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
