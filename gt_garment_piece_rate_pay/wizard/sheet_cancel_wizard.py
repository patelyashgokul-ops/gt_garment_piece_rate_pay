from odoo import api, fields, models


class SheetCancelWizard(models.TransientModel):
    _name = 'gt.gpr.sheet.cancel.wizard'
    _description = 'Cancel Earnings Sheet and Release Reservations'
    _check_company_auto = True
    sheet_id = fields.Many2one('gt.gpr.sheet', required=True, check_company=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company)
    cancellation_reason = fields.Text(required=True)
    reserved_earning_count = fields.Integer(compute='_compute_counts')
    reserved_adjustment_count = fields.Integer(compute='_compute_counts')
    cancellation_warning = fields.Text(default='Active sources become available again. Historical allocations remain. Approval does not represent payment.', readonly=True)

    @api.depends('sheet_id')
    def _compute_counts(self):
        for rec in self:
            allocations = rec.sheet_id.allocation_ids.filtered(lambda a: a.state == 'reserved')
            rec.reserved_earning_count = len(allocations.earning_entry_id)
            rec.reserved_adjustment_count = len(allocations.adjustment_id)

    def action_cancel(self):
        self.ensure_one()
        self.check_access('read')
        self.sheet_id.action_cancel(self.cancellation_reason)
        return {'type': 'ir.actions.act_window_close'}
