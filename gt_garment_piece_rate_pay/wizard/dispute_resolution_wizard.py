from odoo import fields, models
from ..models.earnings_dispute import RESOLUTIONS


class DisputeResolutionWizard(models.TransientModel):
    _name = 'gt.gpr.dispute.resolution.wizard'
    _description = 'Resolve Worker Earnings Dispute'
    _check_company_auto = True
    dispute_id = fields.Many2one('gt.gpr.earnings.dispute', required=True, check_company=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company)
    resolution_type = fields.Selection(RESOLUTIONS, required=True)
    resolution_notes = fields.Text(required=True)
    external_reference = fields.Char()
    reject = fields.Boolean()

    def action_resolve(self):
        self.ensure_one()
        self.check_access('read')
        self.dispute_id.action_resolve(self.resolution_type, self.resolution_notes, self.external_reference or '', self.reject)
        return {'type': 'ir.actions.act_window_close'}
