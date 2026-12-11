from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from ..models.bundle import require_role
from ..models.quality_common import quantity


class ReworkWizard(models.TransientModel):
    _name = 'gt.gpr.rework.wizard'
    _description = 'Rework Workflow'
    _check_company_auto = True

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    mode = fields.Selection([(s, s.title()) for s in ('assign', 'complete', 'inspect', 'cancel')], required=True, default='assign')
    rework_id = fields.Many2one('gt.gpr.rework', check_company=True)
    work_entry_id = fields.Many2one('gt.gpr.work.entry', check_company=True)
    source_quality_review_id = fields.Many2one('gt.gpr.quality.review', check_company=True, domain="[('company_id', '=', company_id), ('state', '=', 'confirmed'), ('rejected_quantity', '>', 0)]")
    rework_worker_id = fields.Many2one('gt.gpr.worker', check_company=True, domain="[('company_id', '=', company_id)]")
    requested_quantity = fields.Integer()
    accepted_quantity = fields.Integer()
    rejected_quantity = fields.Integer()
    work_date = fields.Date(default=fields.Date.context_today)
    notes = fields.Text()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            for key in ('requested_quantity', 'accepted_quantity', 'rejected_quantity'):
                if key in vals:
                    vals[key] = quantity(vals[key])
        return super().create(vals_list)

    def write(self, vals):
        vals = dict(vals)
        for key in ('requested_quantity', 'accepted_quantity', 'rejected_quantity'):
            if key in vals:
                vals[key] = quantity(vals[key])
        return super().write(vals)

    def action_apply(self):
        self.ensure_one()
        self.check_access('read')
        if self.create_uid != self.env.user:
            raise AccessError(_('Only the wizard owner may submit this action.'))
        record = self.rework_id
        if self.mode == 'assign':
            record = self.env['gt.gpr.rework'].create(dict(source_quality_review_id=self.source_quality_review_id.id,
                rework_worker_id=self.rework_worker_id.id, requested_quantity=self.requested_quantity, notes=self.notes))
        elif self.mode == 'complete':
            record.action_complete(self.work_date)
        elif self.mode == 'inspect':
            record.action_inspect(self.accepted_quantity, self.rejected_quantity)
        elif self.mode == 'cancel':
            record.action_cancel(self.notes)
        return {'type': 'ir.actions.act_window', 'res_model': 'gt.gpr.rework', 'res_id': record.id, 'view_mode': 'form'}


class ReworkActions(models.Model):
    _inherit = 'gt.gpr.rework'

    def action_completion_wizard(self):
        return self.action_workflow('complete')

    def action_inspection_wizard(self):
        return self.action_workflow('inspect')

    def action_cancellation_wizard(self):
        return self.action_workflow('cancel')

    def action_workflow(self, mode):
        self.ensure_one()
        self.check_access('read')
        require_role(self.env, ('quality', 'manager') if mode == 'inspect' else ('supervisor', 'manager'))
        if mode not in ('complete', 'inspect', 'cancel'):
            raise ValidationError(_('Invalid rework action.'))
        return {'type': 'ir.actions.act_window', 'res_model': 'gt.gpr.rework.wizard', 'view_mode': 'form', 'target': 'new',
                'context': {'default_mode': mode, 'default_rework_id': self.id, 'default_company_id': self.company_id.id}}
