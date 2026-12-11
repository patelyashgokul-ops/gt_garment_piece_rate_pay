from odoo import fields, models, _
from odoo.exceptions import AccessError


class RateResolutionWizard(models.TransientModel):
    _name = 'gt.gpr.rate.resolution.wizard'
    _description = 'Documented Historical Rate Resolution'
    _check_company_auto = True

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    work_entry_id = fields.Many2one('gt.gpr.work.entry', required=True, check_company=True)
    resolution_notes = fields.Text(required=True)
    resolution_reference = fields.Char()

    def action_resolve(self):
        self.ensure_one()
        self.check_access('read')
        if self.create_uid != self.env.user:
            raise AccessError(_('Only the wizard owner may resolve this issue.'))
        success = self.work_entry_id.action_resolve_rate(self.resolution_notes, self.resolution_reference or '')
        return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
            'title': _('Historical Resolution'), 'message': _('Resolved.') if success else _('Still unresolved. Review the financial exception.'),
            'type': 'success' if success else 'warning', 'sticky': not success}}
