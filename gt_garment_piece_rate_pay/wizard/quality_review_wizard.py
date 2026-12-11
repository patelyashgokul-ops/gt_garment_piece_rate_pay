from uuid import uuid4
from odoo import api, fields, models, _
from odoo.exceptions import AccessError
from ..models.bundle import require_role
from ..models.quality_common import quantity


class QualityReviewWizard(models.TransientModel):
    _name = 'gt.gpr.quality.review.wizard'
    _description = 'Fast Quality Inspection'
    _check_company_auto = True

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    work_entry_id = fields.Many2one('gt.gpr.work.entry', required=True, check_company=True, domain="[('company_id', '=', company_id), ('state', '=', 'recorded')]")
    bundle_id = fields.Many2one(related='work_entry_id.bundle_id', readonly=True)
    worker_id = fields.Many2one(related='work_entry_id.worker_id', readonly=True)
    product_id = fields.Many2one(related='work_entry_id.product_id', readonly=True)
    operation_id = fields.Many2one(related='work_entry_id.operation_id', readonly=True)
    completed_quantity = fields.Integer(related='work_entry_id.completed_quantity')
    previously_accepted_quantity = fields.Integer(related='work_entry_id.accepted_quantity', string='Previously Accepted')
    previously_rejected_quantity = fields.Integer(related='work_entry_id.rejected_quantity', string='Previously Rejected')
    pending_quantity = fields.Integer(related='work_entry_id.pending_quality_quantity')
    inspected_quantity = fields.Integer(required=True)
    accepted_quantity = fields.Integer(required=True)
    rejected_quantity = fields.Integer(required=True)
    rejection_reason_id = fields.Many2one('gt.gpr.rejection.reason', check_company=True, domain="[('company_id', '=', company_id)]")
    inspection_notes = fields.Text()
    inspection_date = fields.Date(required=True, default=fields.Date.context_today)
    request_token = fields.Char(required=True, default=lambda self: uuid4().hex, readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            for key in ('inspected_quantity', 'accepted_quantity', 'rejected_quantity'):
                if key in vals:
                    vals[key] = quantity(vals[key])
        return super().create(vals_list)

    def write(self, vals):
        vals = dict(vals)
        for key in ('inspected_quantity', 'accepted_quantity', 'rejected_quantity'):
            if key in vals:
                vals[key] = quantity(vals[key])
        return super().write(vals)

    @api.onchange('work_entry_id')
    def _onchange_entry(self):
        self.inspected_quantity = self.work_entry_id.pending_quality_quantity
        self.accepted_quantity = self.inspected_quantity
        self.rejected_quantity = 0

    @api.onchange('inspected_quantity', 'accepted_quantity')
    def _onchange_quantities(self):
        self.rejected_quantity = max(0, self.inspected_quantity - self.accepted_quantity)

    def action_confirm(self):
        self.ensure_one()
        require_role(self.env, ('quality', 'manager'))
        self.check_access('read')
        if self.create_uid != self.env.user:
            raise AccessError(_('Only the wizard owner may submit this inspection.'))
        review = self.env['gt.gpr.quality.review'].submit_review(self.work_entry_id.id,
            self.inspected_quantity, self.accepted_quantity, self.rejected_quantity, self.request_token,
            self.rejection_reason_id.id, self.inspection_date, self.inspection_notes or '')
        return {'type': 'ir.actions.act_window', 'res_model': review._name, 'res_id': review.id, 'view_mode': 'form'}
