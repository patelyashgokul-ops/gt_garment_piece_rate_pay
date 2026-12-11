"""Keep protected evidence private and anchored to its original source."""
from odoo import api, models, _
from odoo.exceptions import AccessError

EVIDENCE = {'gt.gpr.quality.review', 'gt.gpr.rework', 'gt.gpr.exception', 'gt.gpr.rate.snapshot', 'gt.gpr.earning.entry'}
EVIDENCE |= {'gt.gpr.sheet', 'gt.gpr.adjustment', 'gt.gpr.earnings.dispute'}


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
        # Mail may call attachment helpers under sudo. Authenticate the actual
        # business actor against the source before accepting that elevation.
        record = self.env[model].sudo(False).browse(res_id).exists()
        record.ensure_one()
        record.check_access('read')
        if record.company_id.id not in record.env.companies.ids:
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
            model = values.get('res_model', self.env.context.get('default_res_model'))
            if model in EVIDENCE:
                values.setdefault('res_model', model)
                values.setdefault('res_id', self.env.context.get('default_res_id'))
                if values.get('public', self.env.context.get('default_public')) or values.get('access_token', self.env.context.get('default_access_token')):
                    raise AccessError(_('Garment evidence cannot use public sharing defaults.'))
                # Materialize security values before ORM default_get runs.
                values.update(public=False, access_token=False)
            self._validate_garment_evidence(values)
            if values.get('res_model') in EVIDENCE:
                values['company_id'] = self.env[values['res_model']].browse(values['res_id']).company_id.id
            prepared.append(values)
        return super().create(prepared)

    def write(self, values):
        values = dict(values)
        for rec in self:
            if rec.res_model in EVIDENCE:
                rec.check_access('write')
                if set(values) & {'res_model', 'res_id', 'company_id', 'res_field', 'public', 'access_token'}:
                    raise AccessError(_('Evidence cannot be reassigned or publicly shared.'))
                self._validate_garment_evidence(values, rec)
                raise AccessError(_('Retain original evidence; attach additional evidence instead of replacing it.'))
            if values.get('res_model') in EVIDENCE:
                if (rec.res_model not in ('mail.compose.message', 'mail.scheduled.message')
                        or rec.create_uid.id != self.env.uid
                        or set(values) - {'res_model', 'res_id', 'company_id', 'public', 'access_token'}):
                    raise AccessError(_('Only owned staged composer evidence can be bound to an authorized source.'))
                rec.sudo(False).check_access('write')
                self._validate_garment_evidence(values, rec)
                source = self.env[values['res_model']].sudo(False).browse(values['res_id'])
                values.update(company_id=source.company_id.id, public=False, access_token=False)
        return super().write(values)

    def unlink(self):
        if any(r.res_model in EVIDENCE for r in self):
            raise AccessError(_('Retain historical garment evidence.'))
        return super().unlink()


class EvidenceMessage(models.Model):
    _inherit = 'mail.message'

    def _validate_garment_attachments(self):
        """Never turn inaccessible evidence IDs into tokens on another thread."""
        for message in self.sudo():
            for attachment in message.attachment_ids:
                if message.model not in EVIDENCE and attachment.res_model not in EVIDENCE:
                    continue
                attachment.sudo(False).check_access('read')
                if (attachment.res_model, attachment.res_id) != (message.model, message.res_id):
                    raise AccessError(_('Garment evidence must stay on its original authorized source thread.'))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.context.get('default_attachment_ids') and not any(vals.get('attachment_ids') for vals in vals_list):
            return super().create(vals_list)
        with self.env.cr.savepoint():
            messages = super().create(vals_list)
            messages._validate_garment_attachments()
        return messages

    def write(self, values):
        if set(values) & {'attachment_ids', 'model', 'res_id'}:
            with self.env.cr.savepoint():
                result = super().write(values)
                self._validate_garment_attachments()
            return result
        return super().write(values)
