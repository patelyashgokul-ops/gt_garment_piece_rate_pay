from odoo import fields, models


class AdjustmentWizard(models.TransientModel):
    _name = 'gt.gpr.adjustment.wizard'
    _description = 'Document Adjustment Decision'
    _check_company_auto = True
    adjustment_id = fields.Many2one('gt.gpr.adjustment', required=True, check_company=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company)
    reason = fields.Text(required=True)
    decision = fields.Selection([('reject', 'Reject'), ('cancel', 'Cancel Draft')], required=True, default='reject')

    def action_apply(self):
        self.ensure_one()
        self.check_access('read')
        if self.decision == 'reject':
            self.adjustment_id.action_reject(self.reason)
        else:
            self.adjustment_id.action_cancel(self.reason)
        return {'type': 'ir.actions.act_window_close'}
