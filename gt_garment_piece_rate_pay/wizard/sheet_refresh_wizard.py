from odoo import fields, models


class SheetRefreshWizard(models.TransientModel):
    _name = 'gt.gpr.sheet.refresh.wizard'
    _description = 'Refresh Draft Earnings Sources'
    _check_company_auto = True
    sheet_id = fields.Many2one('gt.gpr.sheet', required=True, check_company=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company)
    remove_allocation_ids = fields.Many2many('gt.gpr.earning.allocation', check_company=True, domain="[('sheet_id', '=', sheet_id), ('state', '=', 'reserved')]")
    include_prior_unallocated = fields.Boolean()
    reason = fields.Text()

    def action_refresh(self):
        self.ensure_one()
        self.check_access('read')
        self.sheet_id.action_refresh(self.remove_allocation_ids.ids, self.reason or '', self.include_prior_unallocated)
        return {'type': 'ir.actions.act_window_close'}
