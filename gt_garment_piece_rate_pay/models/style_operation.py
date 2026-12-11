from odoo import api, fields, models


class StyleOperation(models.Model):
    _name = 'gt.gpr.style.operation'
    _inherit = 'gt.gpr.master.mixin'
    _description = 'Garment Style Operation'
    _rec_name = 'product_id'
    _order = 'sequence, operation_id, id'

    product_id = fields.Many2one('product.product', required=True, check_company=True, ondelete='restrict', domain="[('company_id', 'in', [False, company_id])]")
    operation_id = fields.Many2one('gt.gpr.operation', required=True, check_company=True, ondelete='restrict', domain="[('company_id', '=', company_id)]")
    production_line_id = fields.Many2one('gt.gpr.production.line', check_company=True, ondelete='restrict', domain="[('company_id', '=', company_id)]", help='Assignment hint; does not create a separate mapping scope.')
    sequence = fields.Integer(default=10)
    notes = fields.Text()
    _mapping_unique = models.Constraint('UNIQUE(company_id, product_id, operation_id)', 'Product and operation are already mapped in this company.')

    def _company_links(self):
        return ('product_id', 'operation_id', 'production_line_id')

    @api.constrains('company_id', 'product_id', 'operation_id', 'production_line_id')
    def _check_relations(self):
        self._check_owned_relations()

    def write(self, vals):
        # Conservatively freeze mapping identity from creation. Later production
        # models can retain these stable IDs without a migration or history loss.
        from odoo.exceptions import ValidationError
        if any(key in vals and any(r[key].id != vals[key] for r in self) for key in ('product_id', 'operation_id')):
            raise ValidationError('Archive the mapping and create a new mapping instead of changing its identity.')
        return super().write(vals)
