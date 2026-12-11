from uuid import uuid4
import math
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from .bundle import require_role, production_lock, production_today
from .financial_common import authorize, assignee, task, text_required, atomic, validate_inputs
from .quality_common import quantity

DISPUTE_TYPES = [(s, s.replace('_', ' ').title()) for s in ('missing_production_credit', 'incorrect_accepted_quantity',
    'incorrect_rate', 'incorrect_earnings_amount', 'incorrect_worker_attribution', 'missing_rework_compensation', 'duplicate_earnings', 'other')]
RESOLUTIONS = [(s, s.replace('_', ' ').title()) for s in ('no_financial_change', 'historical_rate_resolved',
    'authorized_adjustment', 'externally_handled', 'operational_followup_required')]


class EarningsDispute(models.Model):
    _name = 'gt.gpr.earnings.dispute'
    _inherit = 'gt.gpr.financial.evidence'
    _description = 'Internal Worker Earnings Dispute Desk'
    _check_company_auto = True

    name = fields.Char(required=True, default='New')
    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company, index=True, ondelete='restrict')
    currency_id = fields.Many2one('res.currency', required=True, default=lambda s: s.env.company.currency_id, ondelete='restrict')
    worker_id = fields.Many2one('gt.gpr.worker', required=True, check_company=True, index=True, ondelete='restrict', domain="[('company_id', '=', company_id)]")
    dispute_type = fields.Selection(DISPUTE_TYPES, required=True)
    earning_entry_id = fields.Many2one('gt.gpr.earning.entry', check_company=True, ondelete='restrict')
    sheet_id = fields.Many2one('gt.gpr.sheet', check_company=True, ondelete='restrict')
    sheet_line_id = fields.Many2one('gt.gpr.sheet.line', check_company=True, ondelete='restrict')
    work_entry_id = fields.Many2one('gt.gpr.work.entry', check_company=True, ondelete='restrict')
    quality_review_id = fields.Many2one('gt.gpr.quality.review', check_company=True, ondelete='restrict')
    rework_id = fields.Many2one('gt.gpr.rework', check_company=True, ondelete='restrict')
    exception_id = fields.Many2one('gt.gpr.exception', check_company=True, ondelete='restrict')
    reported_date = fields.Date(required=True, readonly=True, default=lambda s: production_today(s))
    reported_by = fields.Many2one('res.users', required=True, readonly=True, default=lambda s:s.env.user, ondelete='restrict')
    worker_statement = fields.Text(required=True)
    disputed_quantity = fields.Integer()
    disputed_amount = fields.Monetary()
    description = fields.Text(required=True)
    evidence_attachment_ids = fields.Many2many('ir.attachment')
    responsible_id = fields.Many2one('res.users', ondelete='restrict')
    investigation_notes = fields.Text()
    resolution_type = fields.Selection(RESOLUTIONS, readonly=True)
    resolution_notes = fields.Text(readonly=True)
    adjustment_ids = fields.One2many('gt.gpr.adjustment', 'dispute_id', readonly=True)
    external_resolution_reference = fields.Char(readonly=True)
    resolved_by = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    resolved_at = fields.Datetime(readonly=True)
    state = fields.Selection([(s, s.replace('_', ' ').title()) for s in ('open', 'in_review', 'resolved', 'rejected')], default='open', required=True, readonly=True, index=True)

    @api.onchange('company_id')
    def _onchange_company(self):
        self.currency_id = self.company_id.currency_id

    def _inputs(self):
        return {'worker_id', 'dispute_type', 'earning_entry_id', 'sheet_id', 'sheet_line_id', 'work_entry_id',
            'quality_review_id', 'rework_id', 'exception_id', 'worker_statement', 'disputed_quantity', 'disputed_amount',
            'description', 'evidence_attachment_ids', 'investigation_notes'}

    @api.model_create_multi
    @atomic
    def create(self, vals_list):
        require_role(self.env, ('payroll', 'manager'))
        self.check_access('create')
        production_lock(self.env, [v.get('company_id', self.env.company.id) for v in vals_list])
        prepared = []
        for original in vals_list:
            if set(original) - (self._inputs() | {'company_id', 'currency_id'}):
                raise AccessError(_('Dispute audit fields are generated server-side.'))
            vals = dict(original)
            if 'disputed_quantity' in vals:
                vals['disputed_quantity'] = quantity(vals['disputed_quantity'])
            company = self.env['res.company'].browse(vals.setdefault('company_id', self.env.company.id))
            vals.setdefault('currency_id', company.currency_id.id)
            validate_inputs(self.env, vals, company, {'worker_id':'gt.gpr.worker', 'earning_entry_id':'gt.gpr.earning.entry',
                'sheet_id':'gt.gpr.sheet', 'sheet_line_id':'gt.gpr.sheet.line', 'work_entry_id':'gt.gpr.work.entry',
                'quality_review_id':'gt.gpr.quality.review', 'rework_id':'gt.gpr.rework', 'exception_id':'gt.gpr.exception'})
            vals.update(name='GPR-D/' + uuid4().hex, state='open', reported_date=production_today(self), reported_by=self.env.uid)
            prepared.append(vals)
        disputes = self._generate(prepared).with_user(self.env.user)
        disputes._validate_evidence()
        return disputes

    def _validate_evidence(self):
        for rec in self:
            text_required(rec.worker_statement)
            text_required(rec.description)
            if rec.currency_id != rec.company_id.currency_id or not math.isfinite(rec.disputed_amount) or rec.disputed_quantity < 0:
                raise ValidationError(_('Invalid dispute amount, quantity or currency.'))
            for key in ('worker_id', 'earning_entry_id', 'sheet_id', 'sheet_line_id', 'work_entry_id', 'quality_review_id', 'rework_id', 'exception_id'):
                source = rec[key]
                if source:
                    source.check_access('read')
                    if source.company_id != rec.company_id:
                        raise ValidationError(_('Dispute evidence must belong to this company.'))
            attribution_case = rec.dispute_type == 'incorrect_worker_attribution'
            rework_case = rec.dispute_type == 'missing_rework_compensation' and rec.rework_id and (
                rec.rework_id.rework_worker_id == rec.worker_id and rec.rework_id.work_entry_id == rec.earning_entry_id.work_entry_id)
            if rec.earning_entry_id and rec.earning_entry_id.worker_id != rec.worker_id and not (attribution_case or rework_case):
                raise ValidationError(_('Disputed earning belongs to another worker.'))
            if rec.dispute_type == 'missing_rework_compensation' and rec.rework_id and rec.rework_id.rework_worker_id != rec.worker_id:
                raise ValidationError(_('The compensation claimant must match the rework worker.'))
            if rec.sheet_line_id and (rec.sheet_line_id.sheet_id != rec.sheet_id or rec.sheet_line_id.worker_id != rec.worker_id):
                raise ValidationError(_('Disputed sheet line is inconsistent.'))
            if rec.work_entry_id and rec.earning_entry_id and rec.earning_entry_id.work_entry_id != rec.work_entry_id:
                raise ValidationError(_('Production and earning source differ.'))
            for source in (rec.quality_review_id, rec.rework_id, rec.exception_id):
                if source and rec.work_entry_id and source.work_entry_id != rec.work_entry_id:
                    raise ValidationError(_('Disputed production references differ.'))
            attachments = rec.evidence_attachment_ids
            attachments.check_access('read')
            if any(a.public or a.access_token or a.company_id != rec.company_id or a.res_model != rec._name or a.res_id != rec.id for a in attachments):
                raise ValidationError(_('Use private evidence attached directly to this dispute.'))

    def write(self, vals):
        require_role(self.env, ('payroll', 'manager'))
        self.check_access('write')
        production_lock(self.env, self.company_id.ids)
        if set(vals) - {'investigation_notes', 'evidence_attachment_ids'} or any(r.state not in ('open', 'in_review') for r in self):
            raise AccessError(_('Preserve original statements and resolved dispute evidence.'))
        with self.env.cr.savepoint():
            result = self._transition(vals)
            self._validate_evidence()
        return result

    @atomic
    def action_start_investigation(self, responsible_id=None):
        authorize(self)
        if self.state not in ('open', 'in_review'):
            raise ValidationError(_('This dispute is already closed.'))
        responsible = assignee(self.env, responsible_id or self.env.uid, self.company_id, ('payroll', 'manager'))
        self._transition(dict(state='in_review', responsible_id=responsible.id))
        task(self, responsible, _('Investigate worker earnings dispute'))
        return True

    @atomic
    def action_resolve(self, resolution_type, notes, external_reference='', reject=False):
        authorize(self, ('manager',))
        if self.state not in ('open', 'in_review'):
            raise ValidationError(_('Dispute is already closed.'))
        notes = text_required(notes)
        if resolution_type not in dict(RESOLUTIONS):
            raise ValidationError(_('Select a supported resolution.'))
        if resolution_type == 'authorized_adjustment':
            adjustments = self.adjustment_ids.filtered(lambda a: a.state == 'approved')
            if not adjustments or any(a.worker_id != self.worker_id or a.company_id != self.company_id for a in adjustments):
                raise ValidationError(_('Financial resolution requires an approved adjustment for this worker.'))
        if resolution_type in ('externally_handled', 'operational_followup_required') and not (external_reference or '').strip():
            raise ValidationError(_('Record the external resolution or operational follow-up reference.'))
        if resolution_type == 'historical_rate_resolved' and (not self.work_entry_id or not self.work_entry_id.earning_entry_ids
                or self.work_entry_id.exception_ids.filtered(lambda e: e.state != 'resolved' and e.exception_type in ('missing_rate', 'conflicting_rate', 'historical_rate_resolution_required'))):
            raise ValidationError(_('Resolve the historical rate through its authorized workflow first.'))
        self._transition(dict(state='rejected' if reject else 'resolved', resolution_type=resolution_type, resolution_notes=notes,
            external_resolution_reference=external_reference, resolved_by=self.env.uid, resolved_at=fields.Datetime.now()))
        self.sudo().activity_ids.action_done()
        return True

    def action_open_resolution(self):
        self.ensure_one()
        self.check_access('read')
        return dict(type='ir.actions.act_window', res_model='gt.gpr.dispute.resolution.wizard', view_mode='form', target='new',
            context=dict(default_dispute_id=self.id, default_company_id=self.company_id.id))
