from datetime import timedelta
from odoo import fields, Command
from odoo.exceptions import AccessError, ValidationError
from .production_common import ProductionCase


class TestScanStation(ProductionCase):
    def test_S01_worker(self):
        w = self.station(self.bundle(opened=True))
        w.action_validate()
        self.assertEqual(w.worker_id.id,self.worker.id)

    def test_S02_bundle(self):
        b = self.bundle(opened=True)
        w = self.station(b)
        w.action_validate()
        self.assertEqual(w.bundle_id.id,b.id)

    def test_S03_operation(self):
        b = self.bundle(opened=True)
        w = self.station(b)
        w.action_validate()
        self.assertEqual(w.bundle_operation_id.id,b.operation_ids.id)

    def test_S04_unknown_worker(self):
        with self.assertRaises(ValidationError): self.station(self.bundle(),worker_barcode='UNKNOWN').action_validate()

    def test_S05_unknown_bundle(self):
        with self.assertRaises(ValidationError): self.station(self.bundle(),bundle_barcode='UNKNOWN').action_validate()

    def test_S06_unknown_operation(self):
        with self.assertRaises(ValidationError): self.station(self.bundle(),operation_barcode='UNKNOWN').action_validate()

    def test_S07_archived_worker(self):
        self.worker.active = False
        with self.assertRaises(ValidationError): self.station(self.bundle()).action_validate()

    def test_S08_disabled_worker(self):
        self.worker.piece_work_enabled = False
        with self.assertRaises(ValidationError): self.station(self.bundle()).action_validate()

    def test_S09_empty_authorization(self):
        self.worker.allowed_operation_ids = [Command.clear()]
        with self.assertRaises(ValidationError): self.submit(self.bundle(opened=True))

    def test_S10_line_assignment(self):
        self.worker.production_line_id = False
        with self.assertRaises(ValidationError): self.submit(self.bundle(opened=True))

    def test_S11_company_isolation(self):
        b = self.bundle(opened=True)
        with self.assertRaises(AccessError), self.cr.savepoint():
            self.station(b,company_id=self.other_company.id).action_validate()

    def test_S12_leading_zeros(self):
        self.worker.barcode = '0000123'
        w = self.station(self.bundle(opened=True),worker_barcode='  0000123  ')
        w.action_validate()
        self.assertEqual(w.worker_id.id,self.worker.id)

    def test_S13_stale_ids(self):
        w = self.station(self.bundle(opened=True))
        w.action_validate()
        w.worker_id = self.another_worker()
        with self.assertRaises(ValidationError): w.action_submit()

    def test_S14_future_date(self):
        with self.assertRaises(ValidationError): self.submit(self.bundle(opened=True),work_date=fields.Date.context_today(self.env.user)+timedelta(days=1))

    def test_S15_backdate_operator(self):
        yesterday = fields.Date.context_today(self.env.user)-timedelta(days=1)
        with self.assertRaises(AccessError): self.submit(self.bundle(opened=True,production_date=yesterday),work_date=yesterday,backdating_reason='Attempt')

    def test_S16_backdate_supervisor(self):
        yesterday = fields.Date.context_today(self.env.user)-timedelta(days=1)
        b = self.bundle(opened=True,production_date=yesterday)
        with self.assertRaises(ValidationError): self.submit(b,role='supervisor',work_date=yesterday)
        e = self.submit(b,role='supervisor',work_date=yesterday,backdating_reason='Late shift capture')
        self.assertEqual(e.work_date,yesterday)
        self.assertEqual(e.backdating_reason,'Late shift capture')
        self.assertTrue(e.recorded_at)

    def test_scan_retry_reset(self):
        b = self.bundle(opened=True)
        w = self.station(b)
        w.action_validate()
        token = w.request_token
        w.action_submit()
        ref = w.last_entry_reference
        w.action_submit()
        self.assertEqual(w.last_entry_reference,ref)
        self.assertEqual(w.request_token,token)
        self.assertEqual(len(b.work_entry_ids),1)
        w.action_next_bundle()
        self.assertEqual(w.worker_barcode,self.worker.barcode)
        self.assertFalse(w.bundle_id)
        self.assertNotEqual(w.request_token,token)
        w.action_reset()
        self.assertFalse(w.worker_id)
