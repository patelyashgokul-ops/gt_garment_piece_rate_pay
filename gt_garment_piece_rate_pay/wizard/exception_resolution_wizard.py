from odoo import fields, models, _
from odoo.exceptions import AccessError
from ..models.bundle import require_role


class ExceptionResolutionWizard(models.TransientModel):
    _name = 'gt.gpr.exception.resolution.wizard'
    _description = 'Documented Exception Resolution'
    _check_company_auto = True

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    exception_id = fields.Many2one('gt.gpr.exception', check_company=True)
    quality_review_id = fields.Many2one('gt.gpr.quality.review', check_company=True)
    mode = fields.Selection([('resolve', 'Record Resolution or Dispute'), ('assign', 'Assign Responsible User')], required=True, default='resolve')
    responsible_id = fields.Many2one('res.users', domain="[('company_ids', 'in', [company_id])]")
    resolution_notes = fields.Text()
    resolution_reference = fields.Char()

    def action_resolve(self):
        self.ensure_one()
        self.check_access('read')
        if self.create_uid != self.env.user:
            raise AccessError(_('Only the wizard owner may submit this resolution.'))
        if self.mode == 'assign':
            self.exception_id.ensure_one()
            self.responsible_id.ensure_one()
            self.exception_id.action_start_review(self.responsible_id.id)
        elif self.quality_review_id and not self.exception_id:
            self.quality_review_id.action_report_dispute(self.resolution_notes)
        else:
            self.exception_id.ensure_one()
            success = self.exception_id.action_resolve(self.resolution_notes, self.resolution_reference or '')
            if not success:
                return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
                    'title': _('Exception Remains Open'), 'message': _('No valid historical agreement was found. Review the approved rate configuration.'),
                    'type': 'warning', 'sticky': True}}
        return {'type': 'ir.actions.act_window_close'}


class ExceptionActions(models.Model):
    _inherit = 'gt.gpr.exception'

    def action_assignment_wizard(self):
        self.ensure_one()
        require_role(self.env, ('payroll', 'manager'))
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'res_model': 'gt.gpr.exception.resolution.wizard', 'view_mode': 'form', 'target': 'new',
                'context': {'default_mode': 'assign', 'default_exception_id': self.id, 'default_company_id': self.company_id.id}}

    def action_resolution_wizard(self):
        self.ensure_one()
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'res_model': 'gt.gpr.exception.resolution.wizard', 'view_mode': 'form', 'target': 'new',
                'context': {'default_exception_id': self.id, 'default_company_id': self.company_id.id}}
