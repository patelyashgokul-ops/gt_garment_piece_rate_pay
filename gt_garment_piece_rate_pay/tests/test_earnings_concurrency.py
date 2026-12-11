from odoo.tests import TransactionCase, tagged
from .test_quality_concurrency import QualityRaceMixin


@tagged('post_install','-at_install')
class TestEarningsConcurrency(QualityRaceMixin, TransactionCase):
    # Inherited race coverage also verifies serialization of cumulative credits.
    def test_C07_snapshot(self):self.race('snapshot')
    def test_C08_deferred_resolution(self):self.race('resolve')
    def test_C09_rounding(self):self.race('within')
