from odoo import api, fields, models


class ProductionLine(models.Model):
    _name = 'gt.gpr.production.line'
    _inherit = 'gt.gpr.master.mixin'
    _description = 'Garment Production Line'
    _order = 'code, id'

    name = fields.Char(required=True)
    code = fields.Char(required=True, copy=False, index=True, default=lambda s: s._default_identifier())
    supervisor_id = fields.Many2one('hr.employee', check_company=True, ondelete='restrict', groups='gt_garment_piece_rate_pay.group_supervisor,gt_garment_piece_rate_pay.group_manager', domain="[('company_id', '=', company_id)]")
    workcenter_id = fields.Many2one('mrp.workcenter', check_company=True, ondelete='restrict', domain="[('company_id', 'in', [False, company_id])]")
    description = fields.Text()
    _code_unique = models.Constraint('UNIQUE(company_id, code)', 'Production line code must be unique within the company.')
    _name_nonempty = models.Constraint("CHECK(length(trim(name)) > 0)", 'Enter a production line name.')

    def _company_links(self):
        return ('supervisor_id', 'workcenter_id')

    @api.constrains('supervisor_id', 'workcenter_id', 'company_id')
    def _check_relations(self):
        self._check_owned_relations()
