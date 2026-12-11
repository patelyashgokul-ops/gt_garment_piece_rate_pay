from uuid import uuid4
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from ..models.bundle import require_role, positive_integer, production_today


class ScanStation(models.TransientModel):
    _name = 'gt.gpr.scan.wizard'
    _description = 'Production Scan Station'

    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company)
    worker_barcode = fields.Char(string='1. Worker Barcode')
    worker_id = fields.Many2one('gt.gpr.worker', readonly=True)
    bundle_barcode = fields.Char(string='2. Bundle Barcode')
    bundle_id = fields.Many2one('gt.gpr.bundle', readonly=True)
    operation_barcode = fields.Char(string='3. Operation Barcode')
    bundle_operation_id = fields.Many2one('gt.gpr.bundle.operation', readonly=True)
    production_line_id = fields.Many2one(related='bundle_id.production_line_id', readonly=True)
    product_id = fields.Many2one(related='bundle_id.product_id', readonly=True)
    work_date = fields.Date(required=True, default=production_today)
    backdating_reason = fields.Text()
    submission_method = fields.Selection([('barcode_scan', 'Barcode Scan / Typed Barcode'), ('authorized_manual_entry', 'Authorized Manual Entry')], required=True, default='barcode_scan')
    completed_quantity = fields.Integer(string='4. Completed Pieces')
    planned_quantity = fields.Integer(related='bundle_operation_id.planned_quantity', readonly=True)
    already_completed_quantity = fields.Integer(related='bundle_operation_id.completed_quantity', readonly=True)
    remaining_quantity = fields.Integer(related='bundle_operation_id.remaining_quantity', readonly=True)
    request_token = fields.Char(required=True, default=lambda s: uuid4().hex, readonly=True)
    last_entry_reference = fields.Char(readonly=True)
    feedback_message = fields.Char(readonly=True)

    def _check_session(self):
        self.ensure_one()
        self.check_access('write')
        if self.create_uid != self.env.user:
            raise AccessError(_('Use your own scan station session.'))
        require_role(self.env, ('operator', 'supervisor', 'manager'))
        # Reject a stale station after switching the currently selected company.
        if self.company_id != self.env.company or self.company_id.id not in self.env.companies.ids:
            raise AccessError(_('Reset the scan station for the currently selected company.'))

    def _resolve(self):
        self._check_session()
        normalize = self.env['gt.gpr.worker']._clean_identifier
        worker = self.env['gt.gpr.worker'].search([('company_id', '=', self.company_id.id), ('barcode', '=', normalize(self.worker_barcode))], limit=1)
        if not worker:
            raise ValidationError(_('Unknown worker barcode.'))
        worker._ensure_production_eligible()
        bundle = self.env['gt.gpr.bundle'].search([('company_id', '=', self.company_id.id), ('barcode', '=', normalize(self.bundle_barcode))], limit=1)
        if not bundle:
            raise ValidationError(_('Unknown bundle barcode.'))
        operation = self.env['gt.gpr.operation'].search([('company_id', '=', self.company_id.id), ('barcode', '=', normalize(self.operation_barcode))], limit=1)
        if not operation:
            raise ValidationError(_('Unknown operation barcode.'))
        op = self.env['gt.gpr.bundle.operation'].search([('bundle_id', '=', bundle.id), ('operation_id', '=', operation.id)], limit=1)
        if not op:
            raise ValidationError(_('Operation is not applicable to the bundle.'))
        worker._ensure_production_eligible(operation)
        if worker.production_line_id != bundle.production_line_id:
            raise ValidationError(_('Worker production line must match the bundle.'))
        return worker, bundle, op

    @api.onchange('company_id', 'worker_barcode')
    def _onchange_worker(self):
        self.worker_id = False
        self.bundle_barcode = self.operation_barcode = False
        self.bundle_id = self.bundle_operation_id = False
        self.completed_quantity = 0
        self.request_token = uuid4().hex
        self.feedback_message = False

    @api.onchange('bundle_barcode')
    def _onchange_bundle(self):
        self.bundle_id = self.bundle_operation_id = False
        self.operation_barcode = False
        self.completed_quantity = 0
        self.request_token = uuid4().hex
        self.feedback_message = False

    @api.onchange('operation_barcode', 'completed_quantity', 'work_date', 'backdating_reason', 'submission_method')
    def _onchange_payload(self):
        self.request_token = uuid4().hex
        self.feedback_message = False

    def _display_action(self):
        return {'type': 'ir.actions.act_window', 'name': _('Production Scan Station'), 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form', 'target': 'current'}

    def action_validate(self):
        worker, bundle, op = self._resolve()
        if bundle.state != 'open' or not bundle.active:
            raise ValidationError(_('Bundle is not open for production.'))
        positive_integer(self.completed_quantity)
        self.write({'worker_id': worker.id, 'bundle_id': bundle.id, 'bundle_operation_id': op.id, 'feedback_message': _('Review the production details, then submit.')})
        return self._display_action()

    def action_submit(self):
        worker, bundle, op = self._resolve()
        if self.worker_id != worker or self.bundle_id != bundle or self.bundle_operation_id != op:
            raise ValidationError(_('Scan details changed. Validate the production details again.'))
        previous = self.env['gt.gpr.work.entry'].search([('company_id', '=', self.company_id.id), ('request_token', '=', self.request_token)], limit=1)
        entry = self.env['gt.gpr.work.entry'].submit_production(self.company_id.id, worker.id, op.id,
            self.completed_quantity, self.request_token, work_date=self.work_date,
            backdating_reason=self.backdating_reason or '', submission_method=self.submission_method)
        self.write({'last_entry_reference': entry.name, 'feedback_message': _('This submission was already recorded.') if previous else _('Production recorded: %s pieces.', entry.completed_quantity)})
        # Keep the token and successful payload until explicit Next/Reset; retries
        # therefore identify the original request even after an RPC response loss.
        return self._display_action()

    def action_next_bundle(self):
        self._check_session()
        self.write({'bundle_barcode': False, 'operation_barcode': False, 'bundle_id': False, 'bundle_operation_id': False, 'completed_quantity': 0, 'request_token': uuid4().hex, 'work_date': production_today(self), 'backdating_reason': False, 'feedback_message': False})
        return self._display_action()

    def action_reset(self):
        self.ensure_one()
        self.check_access('write')
        require_role(self.env, ('operator', 'supervisor', 'manager'))
        self.write({'company_id': self.env.company.id, 'worker_barcode': False, 'worker_id': False})
        return self.action_next_bundle()
