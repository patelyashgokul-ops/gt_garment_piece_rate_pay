from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class Operation(models.Model):
    _name = 'gt.gpr.operation'
    _inherit = 'gt.gpr.master.mixin'
    _description = 'Garment Operation'
    _order = 'sequence, code, id'

    name = fields.Char(required=True)
    code = fields.Char(required=True, copy=False, index=True, default=lambda s: s._default_identifier())
    barcode = fields.Char(required=True, copy=False, index=True, default=lambda s: s._default_identifier(), help='Operation identifier only; never an authentication credential.')
    sequence = fields.Integer(default=10)
    description = fields.Text()
    operation_type = fields.Selection([(x, x.title()) for x in ('cutting', 'stitching', 'finishing', 'ironing', 'packing', 'other')], required=True, default='stitching')
    _code_unique = models.Constraint('UNIQUE(company_id, code)', 'Operation code must be unique in its company, including archived records.')
    _barcode_unique = models.Constraint('UNIQUE(company_id, barcode)', 'Operation barcode must be unique in its company, including archived records.')

    def init(self):
        self.env.cr.execute('''CREATE TABLE IF NOT EXISTS gt_gpr_reference_guard (
            namespace varchar NOT NULL, record_id integer NOT NULL,
            revision bigint NOT NULL DEFAULT 0, PRIMARY KEY(namespace, record_id))''')

    @api.constrains('name')
    def _check_name(self):
        if any(not r.name or not r.name.strip() for r in self):
            raise ValidationError(_('Enter an operation name.'))
