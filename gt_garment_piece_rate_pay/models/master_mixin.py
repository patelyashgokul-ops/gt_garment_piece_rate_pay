from uuid import uuid4

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError, UserError


class MasterMixin(models.AbstractModel):
    """Company ownership and historical master retention shared by Phase 1."""
    _name = 'gt.gpr.master.mixin'
    _description = 'Garment company and history safeguards'
    _check_company_auto = True

    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company, index=True)
    active = fields.Boolean(default=True)

    @api.model
    def _default_identifier(self):
        return f'{self.env.company.id}-{uuid4().hex.upper()}'

    def _validate_company_access(self, company_id):
        if not company_id or company_id not in self.env.companies.ids:
            raise AccessError(_('Select a company enabled in your current session.'))

    @api.model_create_multi
    def create(self, vals_list):
        self.check_access('create')
        prepared = []
        for original in vals_list:
            vals = dict(original)
            company = vals.setdefault('company_id', self.env.company.id)
            self._validate_company_access(company)
            for key in ('code', 'worker_code', 'barcode'):
                if key not in self._fields:
                    continue
                if key not in vals:
                    # UUIDs avoid sequence collisions across companies and imports.
                    vals[key] = f'{company}-{uuid4().hex.upper()}'
                vals[key] = self._clean_identifier(vals[key])
            if 'name' in vals:
                vals['name'] = (vals['name'] or '').strip()
            prepared.append(vals)
        return super().create(prepared)

    @api.model
    def _clean_identifier(self, value):
        if not isinstance(value, str) or not value.strip():
            raise ValidationError(_('Identifiers cannot be empty.'))
        return value.strip().upper()

    def write(self, vals):
        self.check_access('write')
        vals = dict(vals)
        for rec in self:
            rec._validate_company_access(rec.company_id.id)
            if 'company_id' in vals and vals['company_id'] != rec.company_id.id:
                raise ValidationError(_('Company ownership cannot be reassigned. Create a new record.'))
        for key in ('code', 'worker_code', 'barcode'):
            if key in vals and key in self._fields:
                vals[key] = self._clean_identifier(vals[key])
        if 'name' in vals:
            vals['name'] = (vals['name'] or '').strip()
        return super().write(vals)

    @api.constrains('company_id')
    def _check_owned_relations(self):
        # Called explicitly after relationship changes by each concrete model.
        for rec in self:
            for key in rec._company_links():
                related = rec[key]
                for target in related:
                    if target.company_id and target.company_id != rec.company_id:
                        raise ValidationError(_('All related records must belong to the same company or be shared.'))

    def _company_links(self):
        return ()

    def unlink(self):
        self.check_access('unlink')
        raise UserError(_('Archive historical configuration instead of deleting it.'))
