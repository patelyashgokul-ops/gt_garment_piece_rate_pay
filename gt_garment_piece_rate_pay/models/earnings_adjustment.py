import math
from decimal import Decimal
from uuid import uuid4
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from .bundle import require_role, production_lock, production_today, clean_context
from .financial_common import authorize, task, text_required, atomic, validate_inputs

ADJUSTMENT_TYPES = [(s, s.replace('_', ' ').title()) for s in ('additional_piece_earnings',
    'historical_earnings_correction', 'rework_compensation', 'authorized_manual_compensation')]


class EarningsAdjustment(models.Model):
    _name = 'gt.gpr.adjustment'
    _inherit = 'gt.gpr.financial.evidence'
    _description = 'Authorized Financial Entitlement or Correction'
    _check_company_auto = True
    _order = 'id desc'

    name = fields.Char(required=True, default='New', index=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company, index=True, ondelete='restrict')
    currency_id = fields.Many2one('res.currency', required=True, default=lambda s: s.env.company.currency_id, ondelete='restrict')
    worker_id = fields.Many2one('gt.gpr.worker', required=True, check_company=True, index=True, ondelete='restrict', domain="[('company_id', '=', company_id)]")
    adjustment_type = fields.Selection(ADJUSTMENT_TYPES, required=True)
    original_earning_id = fields.Many2one('gt.gpr.earning.entry', check_company=True, index=True, ondelete='restrict')
    original_sheet_id = fields.Many2one('gt.gpr.sheet', check_company=True, ondelete='restrict')
    original_sheet_line_id = fields.Many2one('gt.gpr.sheet.line', check_company=True, ondelete='restrict')
    work_entry_id = fields.Many2one('gt.gpr.work.entry', check_company=True, ondelete='restrict')
    rework_id = fields.Many2one('gt.gpr.rework', check_company=True, index=True, ondelete='restrict')
    exception_id = fields.Many2one('gt.gpr.exception', check_company=True, ondelete='restrict')
    dispute_id = fields.Many2one('gt.gpr.earnings.dispute', check_company=True, index=True, ondelete='restrict')
    production_line_id = fields.Many2one('gt.gpr.production.line', check_company=True, ondelete='restrict', readonly=True)
    amount = fields.Monetary(required=True)
    adjustment_earning_date = fields.Date(index=True, readonly=True)
    calculation_basis = fields.Text(required=True)
    reason = fields.Text(required=True)
    evidence_attachment_ids = fields.Many2many('ir.attachment')
    external_reference = fields.Char()
    correction_case_reference = fields.Char(help='Unique documented error/entitlement identifier; required for every adjustment.')
    requested_by = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    requested_at = fields.Datetime(readonly=True)
    submitted_by = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    reviewed_by = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    reviewed_at = fields.Datetime(readonly=True)
    approved_by = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    approved_at = fields.Datetime(readonly=True)
    rejected_by = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    rejected_at = fields.Datetime(readonly=True)
    rejection_reason = fields.Text(readonly=True)
    cancelled_by = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    cancelled_at = fields.Datetime(readonly=True)
    cancellation_reason = fields.Text(readonly=True)
    allocation_ids = fields.One2many('gt.gpr.earning.allocation', 'adjustment_id', readonly=True)
    allocation_status = fields.Selection([('available', 'Available'), ('reserved', 'Reserved'),
        ('included_in_approved_sheet', 'Included in Approved Sheet')], compute='_compute_availability', search='_search_availability')
    state = fields.Selection([(s, s.title()) for s in ('draft', 'submitted', 'approved', 'rejected', 'cancelled')], default='draft', required=True, readonly=True, index=True)

    @api.onchange('company_id')
    def _onchange_company(self):
        self.currency_id = self.company_id.currency_id

    @api.private
    def init(self):
        self.env.cr.execute("CREATE UNIQUE INDEX IF NOT EXISTS gt_gpr_adjustment_rework_once ON gt_gpr_adjustment(rework_id) WHERE state='approved' AND adjustment_type='rework_compensation'")
        self.env.cr.execute("CREATE UNIQUE INDEX IF NOT EXISTS gt_gpr_adjustment_dispute_once ON gt_gpr_adjustment(dispute_id) WHERE state='approved'")
        self.env.cr.execute("CREATE UNIQUE INDEX IF NOT EXISTS gt_gpr_adjustment_case_once ON gt_gpr_adjustment(company_id, correction_case_reference) WHERE state='approved'")

    @api.depends('allocation_ids.state')
    def _compute_availability(self):
        for rec in self:
            active = rec.allocation_ids.filtered(lambda a: a.state != 'released')[:1]
            rec.allocation_status = ('included_in_approved_sheet' if active.state == 'approved' else 'reserved') if active else 'available'

    @api.model
    def _search_availability(self, operator, value):
        if operator not in ('=', '!='):
            return NotImplemented
        if value == 'available':
            return [('allocation_ids','not any' if operator == '=' else 'any',[('state','!=','released')])]
        state = 'approved' if value == 'included_in_approved_sheet' else 'reserved'
        return [('allocation_ids','any' if operator == '=' else 'not any',[('state','=',state)])]

    def _editable(self):
        return {'worker_id', 'adjustment_type', 'original_earning_id', 'original_sheet_id', 'original_sheet_line_id',
            'work_entry_id', 'rework_id', 'exception_id', 'dispute_id', 'amount', 'calculation_basis', 'reason',
            'evidence_attachment_ids', 'external_reference', 'correction_case_reference'}

    @api.model_create_multi
    @atomic
    def create(self, vals_list):
        require_role(self.env, ('payroll', 'manager'))
        self.check_access('create')
        companies = [v.get('company_id', self.env.company.id) for v in vals_list]
        production_lock(self.env, companies)
        prepared = []
        for original in vals_list:
            if set(original) - (self._editable() | {'company_id', 'currency_id'}):
                raise AccessError(_('Financial workflow metadata is generated server-side.'))
            vals = dict(original)
            company = self.env['res.company'].browse(vals.setdefault('company_id', self.env.company.id))
            vals.setdefault('currency_id', company.currency_id.id)
            validate_inputs(self.env, vals, company, {
                'worker_id':'gt.gpr.worker', 'original_earning_id':'gt.gpr.earning.entry',
                'original_sheet_id':'gt.gpr.sheet', 'original_sheet_line_id':'gt.gpr.sheet.line',
                'work_entry_id':'gt.gpr.work.entry', 'rework_id':'gt.gpr.rework',
                'exception_id':'gt.gpr.exception', 'dispute_id':'gt.gpr.earnings.dispute'})
            if vals.get('correction_case_reference'):
                vals['correction_case_reference'] = vals['correction_case_reference'].strip().upper()
            if not math.isfinite(float(vals.get('amount', 0))):
                raise ValidationError(_('Amount must be finite.'))
            vals.update(name='GPR-ADJ/' + uuid4().hex, state='draft', requested_by=self.env.uid, requested_at=fields.Datetime.now())
            prepared.append(vals)
        record = self._generate(prepared).with_user(self.env.user)
        record._validate_adjustment(require_support=False)
        return record

    def write(self, vals):
        require_role(self.env, ('payroll', 'manager'))
        self.check_access('write')
        production_lock(self.env, self.company_id.ids)
        if set(vals) - self._editable() or any(r.state != 'draft' for r in self):
            raise AccessError(_('Only draft financial inputs may be edited. Use authorized workflow actions.'))
        if 'amount' in vals and not math.isfinite(float(vals['amount'])):
            raise ValidationError(_('Amount must be finite.'))
        vals = dict(vals)
        if vals.get('correction_case_reference'):
            vals['correction_case_reference'] = vals['correction_case_reference'].strip().upper()
        for rec in self:
            validate_inputs(self.env, vals, rec.company_id, {
                'worker_id':'gt.gpr.worker', 'original_earning_id':'gt.gpr.earning.entry',
                'original_sheet_id':'gt.gpr.sheet', 'original_sheet_line_id':'gt.gpr.sheet.line',
                'work_entry_id':'gt.gpr.work.entry', 'rework_id':'gt.gpr.rework',
                'exception_id':'gt.gpr.exception', 'dispute_id':'gt.gpr.earnings.dispute'})
        with self.env.cr.savepoint():
            result = super(EarningsAdjustment, self)._transition(vals)
            self._validate_adjustment(require_support=False)
        return result

    def _validate_adjustment(self, require_support=True):
        for rec in self:
            if rec.currency_id != rec.company_id.currency_id or not math.isfinite(rec.amount) or rec.currency_id.is_zero(rec.amount):
                raise ValidationError(_('Use a finite, nonzero company-currency amount.'))
            text_required(rec.reason)
            text_required(rec.calculation_basis)
            text_required(rec.correction_case_reference)
            for key in ('worker_id', 'original_earning_id', 'original_sheet_id', 'original_sheet_line_id', 'work_entry_id', 'rework_id', 'exception_id', 'dispute_id'):
                source = rec[key]
                if source:
                    source.check_access('read')
                    if source.company_id != rec.company_id:
                        raise ValidationError(_('All evidence must belong to this company.'))
            earning = rec.original_earning_id
            if earning and (earning.worker_id != rec.worker_id or earning.currency_id != rec.currency_id):
                raise ValidationError(_('Original earnings must match the corrected worker and currency.'))
            if rec.original_sheet_id and rec.original_sheet_id.state != 'approved':
                raise ValidationError(_('Original sheet must be approved.'))
            if rec.original_sheet_line_id and (rec.original_sheet_line_id.worker_id != rec.worker_id or
                    rec.original_sheet_line_id.sheet_id != rec.original_sheet_id):
                raise ValidationError(_('Original worker summary is inconsistent.'))
            if earning and rec.original_sheet_id and not earning.allocation_ids.filtered(lambda a: a.state == 'approved' and a.sheet_id == rec.original_sheet_id):
                raise ValidationError(_('Original earning was not included in the referenced sheet.'))
            if rec.work_entry_id and earning and rec.work_entry_id != earning.work_entry_id:
                raise ValidationError(_('Production evidence differs from the earning source.'))
            if rec.dispute_id and rec.dispute_id.worker_id != rec.worker_id:
                raise ValidationError(_('Dispute belongs to a different worker.'))
            if rec.adjustment_type == 'historical_earnings_correction' and not earning:
                raise ValidationError(_('Historical corrections require the original earning.'))
            if rec.amount < 0 and (rec.adjustment_type != 'historical_earnings_correction' or not earning or not rec.external_reference):
                raise ValidationError(_('Negative corrections require original earnings and an authorized correction process reference.'))
            if rec.amount < 0:
                text_required(rec.external_reference)
            if rec.adjustment_type == 'rework_compensation':
                if not rec.rework_id or rec.rework_id.rework_worker_id != rec.worker_id or rec.rework_id.state != 'inspected':
                    raise ValidationError(_('Compensation requires inspected rework for the actual rework worker.'))
            elif rec.work_entry_id and rec.work_entry_id.worker_id != rec.worker_id:
                raise ValidationError(_('Production evidence belongs to another worker.'))
            if rec.rework_id and rec.work_entry_id and rec.rework_id.work_entry_id != rec.work_entry_id:
                raise ValidationError(_('Rework and production references differ.'))
            if rec.exception_id and rec.work_entry_id and rec.exception_id.work_entry_id != rec.work_entry_id:
                raise ValidationError(_('Exception and production references differ.'))
            attachments = rec.evidence_attachment_ids
            attachments.check_access('read')
            if any(a.public or a.access_token or a.company_id != rec.company_id or a.res_model != rec._name or a.res_id != rec.id for a in attachments):
                raise ValidationError(_('Attach private evidence directly to this adjustment.'))
            if require_support and not (earning or rec.work_entry_id or rec.rework_id or attachments):
                raise ValidationError(_('Supporting source or evidence is required.'))
            line = earning.production_line_id or rec.rework_id.production_line_id or rec.work_entry_id.production_line_id
            rec._transition({'production_line_id': line.id})

    @atomic
    def action_submit(self):
        authorize(self)
        if self.state == 'submitted':
            return True
        if self.state != 'draft':
            raise ValidationError(_('Only draft adjustments can be submitted.'))
        self._validate_adjustment()
        self._transition(dict(state='submitted', submitted_by=self.env.uid))
        manager = self.env['res.users'].sudo().search([('company_ids', 'in', self.company_id.ids), ('active', '=', True), ('share', '=', False)]).filtered(
            lambda u: u.id not in (self.requested_by.id, self.env.uid) and u.has_group('gt_garment_piece_rate_pay.group_manager'))[:1]
        if manager:
            task(self, manager, _('Financial adjustment awaiting approval'))
        return True

    @atomic
    def action_approve(self):
        authorize(self, ('manager',))
        if self.state == 'approved':
            return True
        if self.state != 'submitted':
            raise ValidationError(_('Submit the adjustment before approval.'))
        if self.env.uid in (self.requested_by.id, self.submitted_by.id):
            raise AccessError(_('Adjustment approver must differ from requester and submitter.'))
        self._validate_adjustment()
        others = self.search([('company_id', '=', self.company_id.id), ('state', '=', 'approved'), ('id', '!=', self.id)])
        if others.filtered(lambda a: a.correction_case_reference == self.correction_case_reference or
                (self.dispute_id and a.dispute_id == self.dispute_id) or
                (self.adjustment_type == 'rework_compensation' and a.rework_id == self.rework_id and a.adjustment_type == self.adjustment_type)):
            raise ValidationError(_('This entitlement, dispute or correction case has already been compensated.'))
        if self.amount < 0:
            negative = others.filtered(lambda a: a.original_earning_id == self.original_earning_id and a.amount < 0)
            corrected = -sum((Decimal(str(a.amount)) for a in negative), Decimal(0)) - Decimal(str(self.amount))
            if corrected > Decimal(str(self.original_earning_id.amount)):
                raise ValidationError(_('Cumulative negative corrections exceed the original credited amount.'))
        self._transition(dict(state='approved', reviewed_by=self.env.uid, reviewed_at=fields.Datetime.now(),
            approved_by=self.env.uid, approved_at=fields.Datetime.now(), adjustment_earning_date=production_today(self)))
        self.sudo().activity_ids.action_done()
        return True

    @atomic
    def action_reject(self, reason):
        authorize(self, ('manager',))
        if self.state != 'submitted':
            raise ValidationError(_('Only submitted adjustments can be rejected.'))
        self._transition(dict(state='rejected', rejected_by=self.env.uid, rejected_at=fields.Datetime.now(), rejection_reason=text_required(reason)))
        self.sudo().activity_ids.action_done()
        return True

    @atomic
    def action_cancel(self, reason):
        authorize(self)
        if self.state != 'draft':
            raise ValidationError(_('Only draft adjustments can be cancelled.'))
        self._transition(dict(state='cancelled', cancelled_by=self.env.uid, cancelled_at=fields.Datetime.now(), cancellation_reason=text_required(reason)))
        return True

    def action_open_decision(self):
        self.ensure_one()
        self.check_access('read')
        return dict(type='ir.actions.act_window', res_model='gt.gpr.adjustment.wizard', view_mode='form', target='new',
            context=dict(default_adjustment_id=self.id, default_company_id=self.company_id.id,
                default_decision='cancel' if self.state == 'draft' else 'reject'))
