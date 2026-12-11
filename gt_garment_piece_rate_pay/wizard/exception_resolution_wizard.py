from odoo import fields, models, _
from odoo.exceptions import AccessError


class ExceptionResolutionWizard(models.TransientModel):
    _name = 'gt.gpr.exception.resolution.wizard'
    _description = 'Documented Exception Resolution'
    _check_company_auto = True

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    exception_id = fields.Many2one('gt.gpr.exception', required=True, check_company=True)
    resolution_notes = fields.Text(required=True)
    resolution_reference = fields.Char()

    def action_resolve(self):
        self.ensure_one()
        self.check_access('read')
        if self.create_uid != self.env.user:
            raise AccessError(_('Only the wizard owner may submit this resolution.'))
        self.exception_id.action_resolve(self.resolution_notes, self.resolution_reference or '')
        return {'type': 'ir.actions.act_window_close'}


class ExceptionActions(models.Model):
    _inherit = 'gt.gpr.exception'

    def action_resolution_wizard(self):
        self.ensure_one()
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'res_model': 'gt.gpr.exception.resolution.wizard', 'view_mode': 'form', 'target': 'new',
                'context': {'default_exception_id': self.id, 'default_company_id': self.company_id.id}}
