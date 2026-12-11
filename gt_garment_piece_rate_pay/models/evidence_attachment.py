"""Keep protected evidence private and anchored to its original source."""
from odoo import api, models, _
from odoo.exceptions import AccessError

EVIDENCE = {'gt.gpr.quality.review', 'gt.gpr.rework', 'gt.gpr.exception', 'gt.gpr.rate.snapshot', 'gt.gpr.earning.entry'}


class EvidenceAttachment(models.Model):
    _inherit = 'ir.attachment'

    @api.model
    def _validate_garment_evidence(self, values, original=None):
        model = values.get('res_model', original.res_model if original else False)
        res_id = values.get('res_id', original.res_id if original else False)
        if model not in EVIDENCE:
            return
        if values.get('public') or values.get('access_token') or (original and (original.public or original.access_token)):
            raise AccessError(_('Garment evidence must remain private without public sharing tokens.'))
        record = self.env[model].browse(res_id).exists()
        record.ensure_one()
        record.check_access('read')
        if record.company_id.id not in self.env.companies.ids:
            raise AccessError(_('Evidence belongs to an unavailable company.'))
        from .bundle import require_role
        require_role(self.env, ('manager', 'quality') if model == 'gt.gpr.quality.review' else
                     ('manager', 'quality', 'supervisor') if model == 'gt.gpr.rework' else ('manager', 'payroll'))
        if 'company_id' in values and values['company_id'] != record.company_id.id:
            raise AccessError(_('Evidence company must match its business source.'))

    @api.model_create_multi
    def create(self, vals_list):
        prepared = []
        for original in vals_list:
            values = dict(original)
            self._validate_garment_evidence(values)
            if values.get('res_model') in EVIDENCE:
                values['company_id'] = self.env[values['res_model']].browse(values['res_id']).company_id.id
            prepared.append(values)
        return super().create(prepared)

    def write(self, values):
        for rec in self:
            if rec.res_model in EVIDENCE:
                rec.check_access('write')
                if set(values) & {'res_model', 'res_id', 'company_id', 'res_field', 'public', 'access_token'}:
                    raise AccessError(_('Evidence cannot be reassigned or publicly shared.'))
                self._validate_garment_evidence(values, rec)
                raise AccessError(_('Retain original evidence; attach additional evidence instead of replacing it.'))
            if values.get('res_model') in EVIDENCE:
                raise AccessError(_('Create private evidence directly against its authorized source.'))
        return super().write(values)

    def unlink(self):
        if any(r.res_model in EVIDENCE for r in self):
            raise AccessError(_('Retain historical garment evidence.'))
        return super().unlink()
