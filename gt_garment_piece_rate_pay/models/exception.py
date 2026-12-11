from uuid import uuid4
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from .bundle import require_role, production_lock
from .quality_common import source_values

RATE_ISSUES = ('missing_rate', 'conflicting_rate', 'invalid_rate_configuration', 'unresolved_accepted_quantity', 'historical_rate_resolution_required')
TYPES = RATE_ISSUES + ('cross_worker_rework_compensation', 'quality_decision_dispute')


class EarningsException(models.Model):
    _name = 'gt.gpr.exception'
    _inherit = ['gt.gpr.immutable.evidence', 'mail.thread', 'mail.activity.mixin']
    _description = 'Auditable Quality and Earnings Exception'
    _check_company_auto = True

    name = fields.Char(required=True)
    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='restrict')
    exception_type = fields.Selection([(s, s.replace('_', ' ').title()) for s in TYPES], required=True)
    exception_category = fields.Selection([('operational', 'Operational'), ('financial', 'Financial')], required=True, index=True)
    severity = fields.Selection([(s, s.title()) for s in ('information', 'warning', 'critical')], required=True)
    source_model_type = fields.Selection([('work_entry', 'Production'), ('rework', 'Rework'), ('quality_review', 'Quality Review')], required=True)
    work_entry_id = fields.Many2one('gt.gpr.work.entry', required=True, index=True, check_company=True, ondelete='restrict')
    quality_review_id = fields.Many2one('gt.gpr.quality.review', check_company=True, ondelete='restrict')
    rework_id = fields.Many2one('gt.gpr.rework', check_company=True, ondelete='restrict')
    worker_id = fields.Many2one('gt.gpr.worker', required=True, check_company=True, ondelete='restrict')
    bundle_id = fields.Many2one('gt.gpr.bundle', required=True, check_company=True, ondelete='restrict')
    operation_id = fields.Many2one('gt.gpr.operation', required=True, check_company=True, ondelete='restrict')
    product_id = fields.Many2one('product.product', required=True, check_company=True, ondelete='restrict')
    responsible_id = fields.Many2one('res.users', ondelete='restrict')
    description = fields.Text(required=True)
    detected_at = fields.Datetime(required=True)
    detected_by = fields.Many2one('res.users', required=True, ondelete='restrict')
    resolution_notes = fields.Text()
    resolution_reference = fields.Char()
    resolved_at = fields.Datetime()
    resolved_by = fields.Many2one('res.users', ondelete='restrict')
    state = fields.Selection([(s, s.replace('_', ' ').title()) for s in ('open', 'in_review', 'resolved')], required=True, index=True)
    deduplication_key = fields.Char(required=True, index=True)

    @api.model
    def _generate(self, values):
        # Operational workflows may detect financial issues. Their actual actor is
        # retained in detected_by without subscribing that actor to financial mail.
        protected = self.with_context(mail_create_nosubscribe=True, mail_create_nolog=True, tracking_disable=True)
        return super(EarningsException, protected)._generate(values)

    def message_subscribe(self, partner_ids=None, subtype_ids=None):
        self.check_access('read')
        for rec in self:
            if rec.exception_category == 'financial' and partner_ids:
                permitted = self.env['res.users'].sudo().search([('partner_id', 'in', partner_ids),
                    ('company_ids', 'in', rec.company_id.ids), ('active', '=', True)])
                permitted = permitted.filtered(lambda u: any(u.has_group('gt_garment_piece_rate_pay.group_' + role) for role in ('manager', 'payroll')))
                if set(partner_ids) - set(permitted.partner_id.ids):
                    raise AccessError(_('Financial exception notifications require authorized financial recipients.'))
        return super().message_subscribe(partner_ids=partner_ids, subtype_ids=subtype_ids)

    def init(self):
        self.env.cr.execute("CREATE UNIQUE INDEX IF NOT EXISTS gt_gpr_exception_open_condition ON gt_gpr_exception(deduplication_key) WHERE state != 'resolved'")

    @api.model
    def _raise_condition(self, entry, kind, description, rework=None, review=None):
        condition = 'historical_rate' if kind in RATE_ISSUES else kind
        key = f'{entry.id}:{condition}:{rework.id if rework else 0}:{review.id if review else 0}'
        previous = self.sudo().search([('deduplication_key', '=', key), ('state', '!=', 'resolved')], limit=1)
        if previous:
            return previous
        vals = {key: value for key, value in source_values(entry).items() if key in self._fields}
        vals.update(name='GPR-X/' + uuid4().hex, exception_type=kind,
                    exception_category='operational' if kind == 'quality_decision_dispute' else 'financial',
                    severity='warning', source_model_type='rework' if rework else ('quality_review' if review else 'work_entry'),
                    rework_id=rework.id if rework else False, quality_review_id=review.id if review else False,
                    description=description, detected_at=fields.Datetime.now(), detected_by=self.env.uid,
                    state='open', deduplication_key=key)
        return self._generate(vals)

    def action_start_review(self, responsible_id=None):
        self.ensure_one()
        require_role(self.env, ('payroll', 'manager'))
        self.check_access('read')
        production_lock(self.env, self.company_id.ids)
        if self.state == 'resolved':
            raise ValidationError(_('Resolved exceptions retain their history.'))
        responsible = self.env['res.users'].browse(responsible_id or self.env.uid).exists()
        responsible.ensure_one()
        responsible.check_access('read')
        if self.company_id not in responsible.company_ids or not any(responsible.has_group('gt_garment_piece_rate_pay.group_' + r) for r in ('payroll', 'manager')):
            raise ValidationError(_('Assign an authorized internal financial user in the source company.'))
        self._transition({'state': 'in_review', 'responsible_id': responsible.id})
        if not self.sudo().activity_ids.filtered(lambda a: a.user_id == responsible):
            self.sudo().activity_schedule('mail.mail_activity_data_todo', user_id=responsible.id, summary=_('Review earnings exception'))
        return True

    def action_resolve(self, notes, reference=''):
        self.ensure_one()
        require_role(self.env, ('manager',))
        self.check_access('read')
        production_lock(self.env, self.company_id.ids)
        if not isinstance(notes, str) or not notes.strip():
            raise ValidationError(_('Document the resolution evidence.'))
        if self.state == 'resolved':
            return True
        if self.exception_type in RATE_ISSUES:
            return self.work_entry_id.action_resolve_rate(notes, reference)
        if self.exception_type == 'cross_worker_rework_compensation' and not (reference or '').strip():
            raise ValidationError(_('Record an authorized external compensation reference or leave this review unresolved for Phase 4.'))
        if self.exception_type == 'quality_decision_dispute' and not (reference or '').strip():
            raise ValidationError(_('A quality dispute needs an authorized correction reference; original evidence remains immutable.'))
        return self._mark_resolved(notes, reference, self.env.uid)

    def _mark_resolved(self, notes, reference, actor):
        self._transition(dict(state='resolved', resolution_notes=notes.strip(), resolution_reference=reference,
                              resolved_at=fields.Datetime.now(), resolved_by=actor))
        self.sudo().activity_ids.action_done()
        return True

    def action_open_source(self, source='work_entry'):
        self.ensure_one()
        self.check_access('read')
        mapping = {'work_entry': 'work_entry_id', 'quality_review': 'quality_review_id', 'rework': 'rework_id'}
        if source not in mapping:
            raise ValidationError(_('Invalid source type.'))
        record = self[mapping[source]]
        record.ensure_one()
        record.check_access('read')
        return {'type': 'ir.actions.act_window', 'res_model': record._name, 'res_id': record.id, 'view_mode': 'form'}
