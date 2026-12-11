from odoo import fields, models, _
from odoo.exceptions import AccessError


class ProductionEntryVoid(models.TransientModel):
    _name = 'gt.gpr.work.entry.void.wizard'
    _description = 'Void Production Entry'

    work_entry_id = fields.Many2one('gt.gpr.work.entry', required=True)
    company_id = fields.Many2one(related='work_entry_id.company_id', readonly=True)
    reason = fields.Text(required=True)
    completed_quantity = fields.Integer(related='work_entry_id.completed_quantity', readonly=True)
    warning_message = fields.Char(readonly=True, default='The original entry remains in the audit history. Its operation capacity will be released.')

    def action_void(self):
        self.ensure_one()
        self.check_access('write')
        if self.create_uid != self.env.user:
            raise AccessError(_('Use your own correction session.'))
        self.work_entry_id.action_void(self.reason)
        return {'type': 'ir.actions.act_window_close'}
