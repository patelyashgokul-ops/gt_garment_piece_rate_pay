import math
from decimal import Decimal, InvalidOperation
from datetime import date

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError


class PieceRate(models.Model):
    _name = 'gt.gpr.rate'
    _inherit = ['gt.gpr.master.mixin', 'mail.thread', 'mail.activity.mixin']
    _description = 'Garment Piece Rate Agreement'
    _order = 'date_start desc, id desc'

    name = fields.Char(required=True, readonly=True, copy=False, default='New')
    currency_id = fields.Many2one(related='company_id.currency_id', store=True, readonly=True)
    product_id = fields.Many2one('product.product', check_company=True, ondelete='restrict', tracking=True, domain="[('company_id', 'in', [False, company_id])]")
    operation_id = fields.Many2one('gt.gpr.operation', required=True, check_company=True, ondelete='restrict', tracking=True, domain="[('company_id', '=', company_id)]")
    worker_id = fields.Many2one('gt.gpr.worker', check_company=True, ondelete='restrict', tracking=True, domain="[('company_id', '=', company_id)]")
    date_start = fields.Date(required=True, tracking=True)
    date_end = fields.Date(tracking=True)
    # Float, not Monetary: preserve six agreed decimals regardless of display currency.
    rate_amount = fields.Float(required=True, digits=(20, 6), tracking=True, help='Agreed amount for the basis quantity, with six decimal places of precision.')
    rate_basis_qty = fields.Integer(required=True, default=1, tracking=True, help='Supported quantities: 1, 10 or 100 pieces.')
    state = fields.Selection([('draft', 'Draft'), ('approved', 'Approved'), ('retired', 'Retired'), ('cancelled', 'Cancelled')], required=True, default='draft', readonly=True, copy=False, tracking=True, index=True)
    approved_by = fields.Many2one('res.users', readonly=True, copy=False, ondelete='restrict')
    approved_at = fields.Datetime(readonly=True, copy=False)
    retired_by = fields.Many2one('res.users', readonly=True, copy=False, ondelete='restrict')
    retired_at = fields.Datetime(readonly=True, copy=False)
    retirement_reason = fields.Text(readonly=True, copy=False)
    retirement_date = fields.Date(copy=False, help='Inclusive last eligible work date. Enter this and a reason before retiring.')
    retirement_request_reason = fields.Text(copy=False)
    agreement_reference = fields.Char(tracking=True)
    agreement_notes = fields.Text(tracking=True)

    _positive = models.Constraint("CHECK(rate_amount > 0 AND rate_amount < 'Infinity'::numeric AND rate_amount != 'NaN'::numeric)", 'Agreed rate must be finite and strictly positive.')
    _basis = models.Constraint('CHECK(rate_basis_qty IN (1, 10, 100))', 'Rate basis must be 1, 10 or 100 pieces.')
    _dates = models.Constraint('CHECK(date_end IS NULL OR date_end >= date_start)', 'End date cannot precede start date.')
    _approval_audit = models.Constraint("CHECK(state NOT IN ('approved', 'retired') OR (approved_by IS NOT NULL AND approved_at IS NOT NULL AND coalesce(length(trim(agreement_reference)), 0) > 0))", 'Approval requires an actor, timestamp and agreement reference.')
    _retirement_audit = models.Constraint("CHECK(state != 'retired' OR (date_end IS NOT NULL AND retired_by IS NOT NULL AND retired_at IS NOT NULL AND coalesce(length(trim(retirement_reason)), 0) > 0))", 'Retirement requires an end date and audit information.')

    def init(self):
        # One custom guard per company serializes eligibility mutations. A row
        # UPDATE, unlike advisory locks alone, detects stale REPEATABLE READ
        # snapshots. Odoo retries SerializationFailure at the request boundary.
        self.env.cr.execute('''CREATE TABLE IF NOT EXISTS gt_gpr_rate_guard (
            company_id integer PRIMARY KEY REFERENCES res_company(id) ON DELETE CASCADE,
            revision bigint NOT NULL DEFAULT 0)''')

    def _lock_companies(self):
        self.check_access('write')
        for company in sorted(set(self.mapped('company_id').ids)):
            self._validate_company_access(company)
            self.env.cr.execute('''INSERT INTO gt_gpr_rate_guard(company_id, revision)
                VALUES (%s, 1) ON CONFLICT (company_id)
                DO UPDATE SET revision = gt_gpr_rate_guard.revision + 1''', [company])
        self.invalidate_recordset()

    def _company_links(self):
        return ('product_id', 'operation_id', 'worker_id')

    @api.constrains('product_id', 'operation_id', 'worker_id', 'company_id')
    def _check_relations(self):
        self._check_owned_relations()

    @api.constrains('rate_amount', 'rate_basis_qty', 'date_start', 'date_end')
    def _check_values(self):
        for rec in self:
            if not math.isfinite(rec.rate_amount) or rec.rate_amount <= 0:
                raise ValidationError(_('Rate amount must be finite and strictly positive.'))
            if rec.rate_basis_qty not in (1, 10, 100):
                raise ValidationError(_('Rate basis must be 1, 10 or 100.'))
            if not rec.date_start or (rec.date_end and rec.date_end < rec.date_start):
                raise ValidationError(_('Enter a valid inclusive effective date range.'))

    @api.model_create_multi
    def create(self, vals_list):
        self.check_access('create')
        defaults = self.default_get(['rate_basis_qty', 'rate_amount'])
        vals_list = [dict(values) for values in vals_list]
        for vals in vals_list:
            vals.setdefault('rate_basis_qty', defaults.get('rate_basis_qty', 1))
            vals.setdefault('rate_amount', defaults.get('rate_amount', 0))
            self._validate_basis_input(vals)
            if vals.get('state', 'draft') != 'draft' or any(k in vals for k in self._audit_fields()):
                raise AccessError(_('Agreements must be created as drafts and approved through the approval action.'))
            if 'currency_id' in vals:
                raise ValidationError(_('Company currency is derived automatically.'))
            if not math.isfinite(float(vals.get('rate_amount', 0))):
                raise ValidationError(_('Rate amount must be finite.'))
            # Explicit safe values also defeat context/default_get injection.
            vals['state'] = 'draft'
            vals.update({key: False for key in self._audit_fields()})
            company_id = vals.setdefault('company_id', self.env.company.id)
            self._validate_company_access(company_id)
            vals['currency_id'] = self.env['res.company'].browse(company_id).currency_id.id
            vals['name'] = self.env['ir.sequence'].next_by_code('gt.gpr.rate') or 'New'
        return super().create(vals_list)

    @api.model
    def _audit_fields(self):
        return {'approved_by', 'approved_at', 'retired_by', 'retired_at', 'retirement_reason'}

    def write(self, vals):
        self.check_access('write')
        self._validate_basis_input(vals)
        if set(vals) & (self._audit_fields() | {'state', 'currency_id', 'name'}):
            raise AccessError(_('Use the authorized agreement lifecycle actions.'))
        protected = {'company_id', 'operation_id', 'worker_id', 'product_id', 'date_start', 'date_end', 'rate_amount', 'rate_basis_qty', 'agreement_reference', 'agreement_notes'}
        if set(vals) & protected and any(r.state != 'draft' for r in self):
            raise UserError(_('Historical agreements are immutable. Create a new agreement for a revision.'))
        if 'rate_amount' in vals and not math.isfinite(float(vals['rate_amount'])):
            raise ValidationError(_('Rate amount must be finite.'))
        return super().write(vals)

    @api.model
    def _validate_basis_input(self, vals):
        if 'rate_basis_qty' in vals:
            value = vals['rate_basis_qty']
            if isinstance(value, bool) or str(value) not in ('1', '10', '100'):
                raise ValidationError(_('Rate basis must be an integer: 1, 10 or 100.'))

    def _require_manager(self):
        self.check_access('write')
        if not self.env.user.has_group('gt_garment_piece_rate_pay.group_manager'):
            raise AccessError(_('Only a Garment Piece-Rate Manager may approve or retire agreements.'))

    def _check_overlap(self):
        for rec in self:
            domain = [('id', '!=', rec.id), ('company_id', '=', rec.company_id.id),
                      ('operation_id', '=', rec.operation_id.id), ('worker_id', '=', rec.worker_id.id or False),
                      ('product_id', '=', rec.product_id.id or False), ('state', 'in', ['approved', 'retired']),
                      '|', ('date_end', '=', False), ('date_end', '>=', rec.date_start)]
            if rec.date_end:
                domain.append(('date_start', '<=', rec.date_end))
            if self.with_context(active_test=False).search_count(domain):
                raise ValidationError(_('An eligible agreement already overlaps this inclusive date range and scope.'))

    def action_approve(self):
        self._require_manager()
        self._lock_companies()
        for rec in self.sorted('id'):
            if rec.state != 'draft' or not rec.active:
                raise UserError(_('Only active draft agreements may be approved.'))
            if not (rec.agreement_reference or '').strip():
                raise ValidationError(_('Record the agreed reference before approval.'))
            rec._check_values()
            rec._check_relations()
            rec._check_overlap()
            # Direct super call is private, not an RPC-callable context bypass.
            super(PieceRate, rec).write({'state': 'approved', 'approved_by': self.env.uid, 'approved_at': fields.Datetime.now()})
            rec.message_post(body=_('Agreement approved against reference: %s', rec.agreement_reference))
        return True

    def _latest_recorded_work_date(self):
        """Phase 2 MUST extend this hook for work and earning references.

        No production or earnings models exist in Phase 1. Future extensions
        must lock/read the referenced work before reducing eligibility.
        """
        self.ensure_one()
        return None

    def action_retire(self):
        self._require_manager()
        self._lock_companies()
        for rec in self.sorted('id'):
            end = rec.retirement_date
            reason = (rec.retirement_request_reason or '').strip()
            if rec.state != 'approved' or not end or not reason:
                raise ValidationError(_('Retirement requires an approved agreement, an inclusive end date and a reason.'))
            if end < rec.date_start or end > fields.Date.context_today(rec) or (rec.date_end and end > rec.date_end):
                raise ValidationError(_('Retirement must close eligibility on or before today within the existing range.'))
            last_work = rec._latest_recorded_work_date()
            if last_work and end < last_work:
                raise ValidationError(_('Retirement would invalidate recorded production.'))
            super(PieceRate, rec).write({'state': 'retired', 'date_end': end, 'retired_by': self.env.uid,
                                        'retired_at': fields.Datetime.now(), 'retirement_reason': reason})
            rec.message_post(body=_('Agreement retired through %s. Reason: %s', end, reason))
        return True

    def action_cancel(self):
        self.check_access('write')
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Only draft agreements may be cancelled.'))
            super(PieceRate, rec).write({'state': 'cancelled'})
        return True

    def unlink(self):
        self.check_access('unlink')
        raise UserError(_('Retain agreement audit history; cancel or retire instead of deleting.'))

    @api.model
    def _resolve_rate(self, company, worker, product, operation, work_date):
        """Protected service. Caller must supply the authorized actual work date.

        Historical lookup intentionally does not require the worker/operation to
        be active today. New work must separately call _ensure_production_eligible.
        Return explicit status and a record only on an unambiguous match.
        """
        self.check_access('read')
        for record, model_name in ((company, 'res.company'), (worker, 'gt.gpr.worker'),
                                   (product, 'product.product'), (operation, 'gt.gpr.operation')):
            if not record or record._name != model_name or len(record) != 1:
                raise ValidationError(_('Supply a single company, employee-linked worker, product and operation.'))
        # All access checks use the service caller, even when a trusted internal
        # caller passes recordsets created under a different environment.
        company, worker, product, operation = [record.with_env(self.env) for record in (company, worker, product, operation)]
        self._validate_company_access(company.id)
        if not work_date or not worker or not product or not operation:
            raise ValidationError(_('Company, employee-linked worker, product, operation and actual work date are required.'))
        try:
            work_date = fields.Date.to_date(work_date)
        except (ValueError, TypeError):
            raise ValidationError(_('Invalid production work date.'))
        if not isinstance(work_date, date):
            raise ValidationError(_('Invalid production work date.'))
        for rec in (company, worker, product, operation):
            rec.ensure_one()
            rec.check_access('read')
        if worker.company_id != company or operation.company_id != company or (product.company_id and product.company_id != company):
            raise ValidationError(_('Rate lookup relationships must belong to the permitted company.'))
        candidates = self.with_context(active_test=False).search([
            ('company_id', '=', company.id), ('operation_id', '=', operation.id),
            ('worker_id', 'in', [False, worker.id]), ('product_id', 'in', [False, product.id]),
            ('state', 'in', ['approved', 'retired']), ('date_start', '<=', work_date),
            '|', ('date_end', '=', False), ('date_end', '>=', work_date)])
        for worker_specific, product_specific in ((True, True), (True, False), (False, True), (False, False)):
            matches = candidates.filtered(lambda r: bool(r.worker_id) == worker_specific and bool(r.product_id) == product_specific)
            if len(matches) > 1:
                return {'status': 'conflicting_rate', 'rate': self.browse()}
            if matches:
                return {'status': 'ok', 'rate': matches}
        return {'status': 'missing_rate', 'rate': self.browse()}

    def _calculate_amount(self, accepted_quantity):
        """Keep agreed precision, then round the earning exactly once."""
        self.ensure_one()
        self.check_access('read')
        self._validate_company_access(self.company_id.id)
        try:
            qty = Decimal(str(accepted_quantity))
        except (InvalidOperation, ValueError, TypeError):
            raise ValidationError(_('Accepted quantity must be a finite nonnegative integer.'))
        if not qty.is_finite() or qty < 0 or qty != qty.to_integral_value():
            raise ValidationError(_('Accepted quantity must be a finite nonnegative integer.'))
        self._check_values()
        amount = qty * Decimal(str(self.rate_amount)) / self.rate_basis_qty
        if not math.isfinite(float(amount)):
            raise ValidationError(_('Calculated amount exceeds the supported range.'))
        return {'unrounded_amount': amount, 'amount': self.currency_id.round(float(amount)), 'currency': self.currency_id}
