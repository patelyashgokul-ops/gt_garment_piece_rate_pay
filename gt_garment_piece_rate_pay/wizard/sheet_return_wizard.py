from odoo import fields, models
from odoo.exceptions import ValidationError


class SheetReturnWizard(models.TransientModel):
    _name = 'gt.gpr.sheet.return.wizard'
    _description = 'Return Earnings Sheet with Reason'
    _check_company_auto = True
    sheet_id = fields.Many2one('gt.gpr.sheet', required=True, check_company=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company)
    reason = fields.Text(required=True)
    revision_number = fields.Integer(related='sheet_id.revision_number')
    return_summary = fields.Text(default='Reservations remain on this sheet. Review evidence is preserved and superseded.', readonly=True)

    def action_return(self):
        self.ensure_one()
        self.check_access('read')
        self.sheet_id.action_return_to_draft(self.reason)
        return {'type': 'ir.actions.act_window_close'}
