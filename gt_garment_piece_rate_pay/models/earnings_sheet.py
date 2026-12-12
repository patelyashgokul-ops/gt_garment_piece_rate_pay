from collections import defaultdict
from decimal import Decimal
from datetime import timedelta
from uuid import uuid4
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from .bundle import require_role, production_lock, production_today, clean_context
from .financial_common import authorize, assignee, task, canonical, fingerprint, amount, text_required, atomic
from .earning_entry import HistoricalMonetary

PERIODS = [(s, s.title()) for s in ('daily', 'weekly', 'monthly', 'custom')]
SHEET_TYPES = [('regular', 'Regular'), ('supplementary', 'Supplementary')]


class EarningsSheet(models.Model):
    _name = 'gt.gpr.sheet'
    _inherit = 'gt.gpr.financial.evidence'
    _description = 'Payroll-ready Piece Earnings Sheet (Not Payment)'
    _check_company_auto = True
    _order = 'date_end desc, id desc'

    name = fields.Char(required=True, index=True)
    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='restrict')
    currency_id = fields.Many2one('res.currency', required=True, ondelete='restrict')
    period_type = fields.Selection(PERIODS, required=True)
    date_start = fields.Date(required=True, index=True)
    date_end = fields.Date(required=True, index=True)
    sheet_type = fields.Selection(SHEET_TYPES, required=True)
    original_sheet_id = fields.Many2one('gt.gpr.sheet', check_company=True, ondelete='restrict')
    generation_date = fields.Datetime(required=True)
    include_prior_unallocated = fields.Boolean()
    include_approved_adjustments = fields.Boolean(default=True)
    worker_ids = fields.Many2many('gt.gpr.worker', check_company=True)
    production_line_ids = fields.Many2many('gt.gpr.production.line', check_company=True)
    line_ids = fields.One2many('gt.gpr.sheet.line', 'sheet_id')
    allocation_ids = fields.One2many('gt.gpr.earning.allocation', 'sheet_id')
    prior_allocation_ids = fields.One2many('gt.gpr.earning.allocation', 'sheet_id', domain=[('is_prior_period','=',True)])
    adjustment_ids = fields.Many2many('gt.gpr.adjustment')
    review_ids = fields.One2many('gt.gpr.sheet.review', 'sheet_id')
    worker_count = fields.Integer()
    earning_entry_count = fields.Integer()
    adjustment_count = fields.Integer()
    total_accepted_quantity = fields.Integer()
    total_standard_earnings = HistoricalMonetary()
    total_positive_adjustments = HistoricalMonetary()
    total_negative_adjustments = HistoricalMonetary()
    total_adjustment_amount = HistoricalMonetary()
    total_earnings = HistoricalMonetary()
    prior_period_entry_count = fields.Integer()
    prior_period_earnings = HistoricalMonetary()
    unresolved_exception_count = fields.Integer()
    partial_approval_required = fields.Boolean()
    revision_number = fields.Integer(required=True, default=1)
    approval_snapshot_hash = fields.Char()
    approval_snapshot = fields.Text()
    submitted_snapshot_hash = fields.Char()
    exception_snapshot = fields.Text()
    partial_approval_reason = fields.Text()
    prepared_by = fields.Many2one('res.users', required=True, ondelete='restrict')
    prepared_at = fields.Datetime(required=True)
    submitted_by = fields.Many2one('res.users', ondelete='restrict')
    submitted_at = fields.Datetime()
    reviewed_by = fields.Many2one('res.users', ondelete='restrict')
    reviewed_at = fields.Datetime()
    approved_by = fields.Many2one('res.users', ondelete='restrict')
    approved_at = fields.Datetime()
    returned_by = fields.Many2one('res.users', ondelete='restrict')
    returned_at = fields.Datetime()
    return_reason = fields.Text()
    cancelled_by = fields.Many2one('res.users', ondelete='restrict')
    cancelled_at = fields.Datetime()
    cancellation_reason = fields.Text()
    responsible_id = fields.Many2one('res.users', required=True, ondelete='restrict')
    state = fields.Selection([(s, s.title()) for s in ('draft', 'submitted', 'reviewed', 'approved', 'cancelled')], required=True, index=True)
    notes = fields.Text()
    request_token = fields.Char(required=True, index=True)
    request_fingerprint = fields.Char(required=True)
    generation_result = fields.Text()
    refreshed_by = fields.Many2one('res.users', ondelete='restrict')
    refreshed_at = fields.Datetime()
    _request_unique = models.Constraint('UNIQUE(company_id, request_token)', 'Generation request already exists.')
    _dates = models.Constraint('CHECK(date_end >= date_start)', 'End date must follow start date.')

    @api.model
    def _selection(self, values):
        require_role(self.env, ('payroll', 'manager'))
        company = self.env['res.company'].browse(values.get('company_id', self.env.company.id)).exists()
        company.ensure_one()
        if company.id not in self.env.companies.ids:
            raise AccessError(_('Select an enabled company.'))
        start, end = (fields.Date.to_date(values.get(k)) for k in ('date_start', 'date_end'))
        if not start or not end or start > end:
            raise ValidationError(_('Select a valid inclusive period.'))
        if values.get('period_type', 'custom') not in dict(PERIODS) or values.get('sheet_type', 'regular') not in dict(SHEET_TYPES):
            raise ValidationError(_('Invalid period or sheet type.'))
        scope = dict(company_id=company.id, date_start=str(start), date_end=str(end),
            period_type=values.get('period_type', 'custom'), sheet_type=values.get('sheet_type', 'regular'),
            original_sheet_id=values.get('original_sheet_id') or False,
            include_prior_unallocated=bool(values.get('include_prior_unallocated')),
            include_approved_adjustments=bool(values.get('include_approved_adjustments', True)))
        for key, model in (('worker_ids', 'gt.gpr.worker'), ('production_line_ids', 'gt.gpr.production.line')):
            ids = sorted(set(values.get(key) or []))
            records = self.env[model].with_context(active_test=False).browse(ids).exists()
            records.check_access('read')
            if len(records) != len(ids) or any(r.company_id != company for r in records):
                raise ValidationError(_('Selection must belong to the sheet company.'))
            scope[key] = ids
        if scope['original_sheet_id']:
            original = self.browse(scope['original_sheet_id']).exists()
            original.ensure_one()
            original.check_access('read')
            if original.company_id != company or original.state != 'approved' or scope['sheet_type'] != 'supplementary':
                raise ValidationError(_('Supplementary processing requires an approved original in this company.'))
        return scope

    @api.model
    def _candidates(self, scope):
        domain = [('company_id', '=', scope['company_id'])]
        if scope['worker_ids']:
            domain += [('worker_id', 'in', scope['worker_ids'])]
        upper = min(fields.Date.to_date(scope['date_end']), production_today(self))
        earnings_domain = domain + [('earning_date', '<=', upper)]
        adjustments_domain = domain + [('adjustment_earning_date', '<=', upper), ('state', '=', 'approved')]
        if not scope['include_prior_unallocated']:
            earnings_domain += [('earning_date', '>=', scope['date_start'])]
            adjustments_domain += [('adjustment_earning_date', '>=', scope['date_start'])]
        if scope['production_line_ids']:
            earnings_domain += [('production_line_id', 'in', scope['production_line_ids'])]
            adjustments_domain += [('production_line_id', 'in', scope['production_line_ids'])]
        available = [('allocation_ids', 'not any', [('state', 'in', ['reserved', 'approved'])])]
        earnings = self.env['gt.gpr.earning.entry'].with_context(active_test=False).search(earnings_domain + available, order='id')
        adjustments = self.env['gt.gpr.adjustment'].with_context(active_test=False).search(adjustments_domain + available, order='id') if scope['include_approved_adjustments'] else self.env['gt.gpr.adjustment']
        # Aggregate exclusions in SQL. Carry-forward must never materialize all
        # previously approved historical sources just to exclude them again.
        allocated_domain = [('company_id', '=', scope['company_id']), ('state', 'in', ['reserved', 'approved'])]
        if scope['include_approved_adjustments']:
            allocated_domain += ['|', ('earning_entry_id', 'any', earnings_domain), ('adjustment_id', 'any', adjustments_domain)]
        else:
            allocated_domain += [('earning_entry_id', 'any', earnings_domain)]
        counts = dict(self.env['gt.gpr.earning.allocation']._read_group(allocated_domain, ['state'], ['__count']))
        company_currency = self.env['res.company'].browse(scope['company_id']).currency_id
        if (earnings.currency_id | adjustments.currency_id) - company_currency:
            raise ValidationError(_('An available historical source has an incompatible currency. Resolve externally; amounts cannot be converted or combined.'))
        return earnings, adjustments, {'reserved': counts.get('reserved', 0), 'approved': counts.get('approved', 0)}

    @api.model
    def _exceptions(self, scope):
        domain = [('company_id', '=', scope['company_id']), ('state', '!=', 'resolved'),
            ('work_entry_id.work_date', '<=', min(fields.Date.to_date(scope['date_end']), production_today(self)))]
        if scope['worker_ids']:
            domain += ['|', ('worker_id', 'in', scope['worker_ids']), ('rework_id.rework_worker_id', 'in', scope['worker_ids'])]
        if scope['production_line_ids']:
            domain += [('work_entry_id.production_line_id', 'in', scope['production_line_ids'])]
        if not scope['include_prior_unallocated']:
            domain += ['|', '|', ('work_entry_id.work_date', '>=', scope['date_start']),
                ('work_entry_id.quality_review_ids', 'any', [('acceptance_date', '>=', scope['date_start']), ('acceptance_date', '<=', scope['date_end'])]),
                ('work_entry_id.earning_entry_ids', 'any', [('earning_date', '>=', scope['date_start']), ('earning_date', '<=', scope['date_end'])])]
        exceptions = self.env['gt.gpr.exception'].search(domain, order='id')
        disputes = self.env['gt.gpr.earnings.dispute'].search([('company_id', '=', scope['company_id']),
            ('state', 'in', ['open', 'in_review']), ('reported_date', '<=', scope['date_end'])]
            + ([('worker_id', 'in', scope['worker_ids'])] if scope['worker_ids'] else [])
            + ([('work_entry_id.production_line_id', 'in', scope['production_line_ids'])] if scope['production_line_ids'] else [])
            + ([] if scope['include_prior_unallocated'] else [('reported_date', '>=', scope['date_start'])]), order='id')
        pending = self.env['gt.gpr.adjustment'].search([('company_id', '=', scope['company_id']), ('state', '=', 'submitted'),
            ('requested_at', '<', str(fields.Date.to_date(scope['date_end']) + timedelta(days=1)))]
            + ([('worker_id', 'in', scope['worker_ids'])] if scope['worker_ids'] else [])
            + ([('production_line_id', 'in', scope['production_line_ids'])] if scope['production_line_ids'] else [])
            + ([] if scope['include_prior_unallocated'] else [('requested_at', '>=', scope['date_start'])]), order='id')
        return [dict(model=e._name, id=e.id, worker=e.worker_id.id,
            source=e.work_entry_id.id, description=e.description) for e in exceptions] + [dict(
                model=d._name, id=d.id, worker=d.worker_id.id, source=d.work_entry_id.id, description=d.description) for d in disputes] + [dict(
                model=a._name, id=a.id, worker=a.worker_id.id, source=a.work_entry_id.id, description=a.reason) for a in pending]

    @api.model
    def preview(self, values):
        scope = self._selection(values)
        earnings, adjustments, active = self._candidates(scope)
        standard = sum((Decimal(str(e.amount)) for e in earnings), Decimal(0))
        correction = sum((Decimal(str(a.amount)) for a in adjustments), Decimal(0))
        return dict(candidate_worker_count=len(earnings.worker_id | adjustments.worker_id),
            candidate_earning_count=len(earnings), candidate_adjustment_count=len(adjustments),
            reserved_source_count=active['reserved'],
            approved_source_count=active['approved'],
            prior_period_entry_count=len(earnings.filtered(lambda e: str(e.earning_date) < scope['date_start']))
                + len(adjustments.filtered(lambda a: str(a.adjustment_earning_date) < scope['date_start'])),
            unresolved_exception_count=len(self._exceptions(scope)), estimated_standard_earnings=float(standard),
            estimated_adjustment_amount=float(correction), estimated_total_earnings=float(standard + correction))

    @api.model
    def generate_sheet(self, values, request_token):
        scope = self._selection(values)
        token = text_required(request_token)
        if len(token) > 128:
            raise ValidationError(_('Request token is too long.'))
        production_lock(self.env, [scope['company_id']])
        digest = fingerprint(scope)
        prior = self.search([('company_id', '=', scope['company_id']), ('request_token', '=', token)], limit=1)
        if prior:
            if prior.request_fingerprint != digest:
                raise ValidationError(_('Request token was already used with different generation inputs.'))
            return prior
        with self.env.cr.savepoint():
            earnings, adjustments, active = self._candidates(scope)
            if not earnings and not adjustments:
                raise ValidationError(_('No available sources. Sources may already be reserved or approved; refresh the preview.'))
            company = self.env['res.company'].browse(scope['company_id'])
            vals = dict(scope, worker_ids=[(6, 0, scope['worker_ids'])], production_line_ids=[(6, 0, scope['production_line_ids'])],
                name=self.env['ir.sequence'].with_company(company).next_by_code(self._name) or 'GPR-S/' + uuid4().hex,
                currency_id=company.currency_id.id, generation_date=fields.Datetime.now(),
                prepared_by=self.env.uid, prepared_at=fields.Datetime.now(), responsible_id=self.env.uid,
                revision_number=1, state='draft', request_token=token, request_fingerprint=digest,
                generation_result=canonical(dict(reserved_excluded=active['reserved'],
                    approved_excluded=active['approved'], earning_count=len(earnings), adjustment_count=len(adjustments))))
            sheet = self._generate(vals).with_user(self.env.user)
            sheet._reserve(earnings, adjustments)
            sheet._recalculate()
        return sheet

    def _scope(self):
        self.ensure_one()
        return {k: sorted(self[k].ids) if k in ('worker_ids', 'production_line_ids') else self[k].id if k in ('company_id', 'original_sheet_id') else str(self[k]) if k in ('date_start', 'date_end') else self[k]
            for k in ('company_id', 'period_type', 'date_start', 'date_end', 'sheet_type', 'original_sheet_id',
                      'include_prior_unallocated', 'include_approved_adjustments', 'worker_ids', 'production_line_ids')}

    def _reserve(self, earnings, adjustments):
        lines = {line.worker_id.id: line for line in self.line_ids}
        missing = (earnings.worker_id | adjustments.worker_id).sorted('id').filtered(lambda w:w.id not in lines)
        if missing:
            generated = self.env['gt.gpr.sheet.line']._generate([dict(sheet_id=self.id,
                    company_id=self.company_id.id, currency_id=self.currency_id.id, worker_id=worker.id,
                    employee_id=worker.employee_id.id, worker_name_snapshot=worker.name, worker_code_snapshot=worker.worker_code)
                for worker in missing])
            lines.update({line.worker_id.id:line for line in generated})
        payloads = []
        for sources, kind in ((earnings, 'standard_earning'), (adjustments, 'financial_adjustment')):
            for source in sources:
                if source.company_id != self.company_id or source.currency_id != self.currency_id:
                    raise ValidationError(_('Historical source currency/company differs. Resolve externally; no currency conversion is supported.'))
                standard = kind == 'standard_earning'
                if not standard and source.state != 'approved':
                    raise ValidationError(_('Only approved adjustments are eligible.'))
                day = source.earning_date if standard else source.adjustment_earning_date
                vals = dict(name='GPR-A/' + uuid4().hex, company_id=self.company_id.id, currency_id=self.currency_id.id,
                    sheet_id=self.id, sheet_line_id=lines[source.worker_id.id].id, worker_id=source.worker_id.id,
                    source_type=kind, earning_entry_id=source.id if standard else False, adjustment_id=source.id if not standard else False,
                    source_reference_snapshot=source.name, earning_date_snapshot=day, amount_snapshot=source.amount,
                    is_prior_period=day < self.date_start, allocated_by=self.env.uid, allocated_at=fields.Datetime.now(), state='reserved')
                if standard:
                    vals.update(work_date_snapshot=source.work_date, acceptance_date_snapshot=source.acceptance_date,
                        product_name_snapshot=source.product_id.display_name, operation_name_snapshot=source.operation_id.name,
                        bundle_reference_snapshot=source.bundle_id.name, accepted_quantity_snapshot=source.accepted_quantity,
                        rate_amount_snapshot=source.rate_amount_snapshot, rate_basis_qty_snapshot=source.rate_basis_qty_snapshot)
                payloads.append(vals)
        if payloads:
            self.env['gt.gpr.earning.allocation']._generate(payloads)

    def _summary(self, allocations):
        standard = allocations.filtered(lambda a: a.source_type == 'standard_earning')
        adjustments = allocations - standard
        total = lambda records: float(sum((Decimal(str(a.amount_snapshot)) for a in records), Decimal(0)))
        positive = total(adjustments.filtered(lambda a: a.amount_snapshot > 0))
        negative = total(adjustments.filtered(lambda a: a.amount_snapshot < 0))
        return dict(accepted_quantity=sum(standard.mapped('accepted_quantity_snapshot')), earning_entry_count=len(standard),
            adjustment_count=len(adjustments), standard_earnings=total(standard), positive_adjustments=positive,
            negative_adjustments=negative, total_adjustments=total(adjustments), total_earnings=total(allocations),
            prior_period_earnings=total(allocations.filtered('is_prior_period')))

    def _recalculate(self):
        active = self.allocation_ids.filtered(lambda a: a.state != 'released')
        grouped = defaultdict(list)
        for allocation in active:
            grouped[allocation.worker_id.id].append(allocation.id)
        issues = self._exceptions(self._scope())
        for line in self.line_ids:
            vals = self._summary(self.env['gt.gpr.earning.allocation'].browse(grouped.get(line.worker_id.id, [])))
            vals['unresolved_exception_count'] = sum(e['worker'] == line.worker_id.id for e in issues)
            line._transition(vals)
        totals = self._summary(active)
        self._transition(dict(worker_count=len(grouped), earning_entry_count=totals['earning_entry_count'], adjustment_count=totals['adjustment_count'],
            total_accepted_quantity=totals['accepted_quantity'], total_standard_earnings=totals['standard_earnings'],
            total_positive_adjustments=totals['positive_adjustments'], total_negative_adjustments=totals['negative_adjustments'],
            total_adjustment_amount=totals['total_adjustments'], total_earnings=totals['total_earnings'],
            prior_period_entry_count=len(active.filtered('is_prior_period')), prior_period_earnings=totals['prior_period_earnings'],
            unresolved_exception_count=len(issues), partial_approval_required=bool(issues), exception_snapshot=canonical(issues),
            adjustment_ids=[(6, 0, active.adjustment_id.ids)]))

    def _validate_sources(self):
        if self.currency_id != self.company_id.currency_id:
            raise ValidationError(_('Historical currency differs from the company currency. Resolve externally before approval.'))
        active = self.allocation_ids.filtered(lambda a: a.state != 'released')
        if not active:
            raise ValidationError(_('An earnings sheet must contain an active source.'))
        active.fetch([name for name, field in active._fields.items() if field.store and not field.compute
            and field.type not in ('one2many','many2many')])
        standard_sources, adjustment_sources = active.earning_entry_id, active.adjustment_id
        if (set(standard_sources.exists().ids) != set(standard_sources.ids)
                or set(adjustment_sources.exists().ids) != set(adjustment_sources.ids)):
            raise ValidationError(_('An allocated financial source no longer exists.'))
        # Related records reached through individual allocation rows can lose
        # their shared prefetch set. Fetch the complete source graph explicitly
        # before validating it, including after the company guard clears caches.
        standard_sources.fetch(['company_id','currency_id','worker_id','earning_date','work_date','acceptance_date',
            'amount','accepted_quantity','rate_amount_snapshot','rate_basis_qty_snapshot','work_entry_id',
            'rate_snapshot_id','rate_id','source_quality_review_id','source_rework_id','production_line_id',
            'product_id','operation_id','bundle_id'])
        adjustment_sources.fetch(['company_id','currency_id','worker_id','adjustment_earning_date','amount',
            'state','approved_by','approved_at','correction_case_reference'])
        standard_sources.work_entry_id.fetch(['state'])
        standard_sources.source_quality_review_id.fetch(['state','accepted_quantity','work_entry_id'])
        standard_sources.source_rework_id.fetch(['state','accepted_quantity','work_entry_id'])
        standard_sources.rate_snapshot_id.fetch(['work_entry_id','currency_id','rate_amount_snapshot','rate_basis_qty_snapshot'])
        self.line_ids.fetch([name for name, field in self.env['gt.gpr.sheet.line']._fields.items()
            if field.store and not field.compute and field.type not in ('one2many','many2many')])
        latest_day = min(self.date_end, production_today(self))
        contested = self.env['gt.gpr.earnings.dispute'].search_count([('company_id', '=', self.company_id.id),
            ('state', 'in', ['open', 'in_review']), ('dispute_type', '!=', 'missing_rework_compensation'), '|',
            ('earning_entry_id', 'in', active.earning_entry_id.ids), ('work_entry_id', 'in', active.earning_entry_id.work_entry_id.ids)])
        if contested:
            raise ValidationError(_('Remove directly disputed sources or resolve their investigation before submitting or approving.'))
        by_line = defaultdict(list)
        for a in active:
            by_line[a.sheet_line_id.id].append(a.id)
            source = a.earning_entry_id or a.adjustment_id
            day = source.earning_date if a.earning_entry_id else source.adjustment_earning_date
            if (source.company_id != self.company_id or source.currency_id != self.currency_id
                    or source.worker_id != a.worker_id or a.sheet_line_id.sheet_id != self or a.sheet_line_id.worker_id != a.worker_id
                    or amount(a.amount_snapshot) != amount(source.amount) or a.earning_date_snapshot != day
                    or a.company_id != self.company_id or a.currency_id != self.currency_id
                    or day > latest_day or (day < self.date_start and not self.include_prior_unallocated)):
                raise ValidationError(_('Source identity, date, company, currency or amount does not reconcile.'))
            if a.earning_entry_id:
                event = source.source_quality_review_id or source.source_rework_id
                snapshot = source.rate_snapshot_id
                if (source.work_entry_id.state != 'recorded' or a.accepted_quantity_snapshot != source.accepted_quantity
                    or a.rate_amount_snapshot != source.rate_amount_snapshot or a.rate_basis_qty_snapshot != source.rate_basis_qty_snapshot
                    or a.work_date_snapshot != source.work_date or a.acceptance_date_snapshot != source.acceptance_date
                    or event.state != ('confirmed' if source.source_quality_review_id else 'inspected')
                    or event.accepted_quantity != source.accepted_quantity or event.work_entry_id != source.work_entry_id
                    or snapshot.work_entry_id != source.work_entry_id or snapshot.currency_id != source.currency_id
                    or snapshot.rate_amount_snapshot != source.rate_amount_snapshot or snapshot.rate_basis_qty_snapshot != source.rate_basis_qty_snapshot):
                    raise ValidationError(_('Production quantity or historical rate evidence differs.'))
            elif source.state != 'approved':
                raise ValidationError(_('Adjustment approval is no longer valid.'))
        for line in self.line_ids:
            expected = self._summary(self.env['gt.gpr.earning.allocation'].browse(by_line[line.id]))
            if any(amount(line[k]) != amount(v) for k, v in expected.items()):
                raise ValidationError(_('Worker totals do not reconcile.'))
            if line.total_earnings < 0:
                raise ValidationError(_('Negative worker earnings cannot be offset by another worker. Keep the correction available for review.'))
        if amount(self.total_earnings) != amount(self._summary(active)['total_earnings']):
            raise ValidationError(_('Sheet totals do not reconcile.'))
        return active

    def _snapshot(self):
        active = self.allocation_ids.filtered(lambda a: a.state != 'released').sorted('id')
        summary_keys = tuple(self._summary(active))
        return dict(company=self.company_id.id, currency=self.currency_id.id, scope=self._scope(), revision=self.revision_number,
            sources=[dict(id=a.id, worker=a.worker_id.id, line=a.sheet_line_id.id, earning=a.earning_entry_id.id,
                adjustment=a.adjustment_id.id, work_date=a.work_date_snapshot, acceptance=a.acceptance_date_snapshot,
                earning_date=a.earning_date_snapshot, quantity=a.accepted_quantity_snapshot, rate=amount(a.rate_amount_snapshot),
                basis=a.rate_basis_qty_snapshot, amount=amount(a.amount_snapshot), prior=a.is_prior_period,
                reference=a.source_reference_snapshot, product=a.product_name_snapshot, operation=a.operation_name_snapshot,
                bundle=a.bundle_reference_snapshot,
                source_identity={key:a.earning_entry_id[key].id for key in ('work_entry_id','rate_snapshot_id','rate_id',
                    'source_quality_review_id','source_rework_id','production_line_id','product_id','operation_id','bundle_id')}
                    if a.earning_entry_id else dict(approved_by=a.adjustment_id.approved_by.id,
                        approved_at=str(a.adjustment_id.approved_at),case=a.adjustment_id.correction_case_reference)) for a in active],
            workers=[dict(id=l.worker_id.id, employee=l.employee_id.id, name=l.worker_name_snapshot, code=l.worker_code_snapshot,
                **{k: amount(l[k]) for k in summary_keys}) for l in self.line_ids.sorted(lambda line: line.worker_id.id)],
            total=amount(self.total_earnings), exceptions=self.exception_snapshot)

    @atomic
    def action_submit(self, reviewer_id=None):
        authorize(self, ('payroll', 'manager'))
        if self.state == 'submitted':
            return True
        if self.state != 'draft':
            raise ValidationError(_('Only draft sheets may be submitted.'))
        reviewer = assignee(self.env, reviewer_id, self.company_id, ('supervisor', 'manager')) if reviewer_id else self.env['res.users'].sudo().search([
            ('company_ids', 'in', self.company_id.ids), ('active', '=', True), ('share', '=', False)]).filtered(
                lambda u: u.id != self.env.uid and u.has_group('gt_garment_piece_rate_pay.group_supervisor'))[:1]
        if not reviewer:
            raise ValidationError(_('Assign an authorized production reviewer.'))
        self._recalculate()
        self._validate_sources()
        digest = fingerprint(self._snapshot())
        self._transition(dict(state='submitted', submitted_by=self.env.uid, submitted_at=fields.Datetime.now(), submitted_snapshot_hash=digest))
        operational = [dict(worker=a.sheet_line_id.worker_name_snapshot, worker_code=a.sheet_line_id.worker_code_snapshot,
            bundle=a.bundle_reference_snapshot, operation=a.operation_name_snapshot, quantity=a.accepted_quantity_snapshot,
            work_date=str(a.work_date_snapshot), acceptance_date=str(a.acceptance_date_snapshot),
            production_line=a.earning_entry_id.production_line_id.name) for a in self.allocation_ids if a.state == 'reserved' and a.earning_entry_id]
        production_workers = self.allocation_ids.filtered(lambda a:a.state == 'reserved' and a.earning_entry_id).worker_id
        active_workers = self.allocation_ids.filtered(lambda a:a.state == 'reserved').worker_id
        for line in self.line_ids.filtered(lambda line:line.worker_id in active_workers - production_workers):
            operational.append(dict(worker=line.worker_name_snapshot,worker_code=line.worker_code_snapshot,
                bundle='-',operation=_('No standard production in this revision'),quantity=0,
                work_date='-',acceptance_date='-',production_line='-'))
        review = self.env['gt.gpr.sheet.review']._generate(dict(name='Production Review/' + uuid4().hex,
            company_id=self.company_id.id, sheet_id=self.id, revision_number=self.revision_number,
            review_reference=self.name, worker_count=self.worker_count, accepted_operation_quantity=self.total_accepted_quantity,
            production_source_count=self.earning_entry_count, operational_exception_count=self.env['gt.gpr.exception'].search_count([
                ('work_entry_id', 'in', self.allocation_ids.earning_entry_id.work_entry_id.ids), ('state', '!=', 'resolved'), ('exception_category', '=', 'operational')]),
            operational_review_lines='\n\n'.join(
                'Worker: {worker} [{worker_code}]\nBundle: {bundle} | Operation: {operation} | Accepted operation-pieces: {quantity}\n'
                'Work date: {work_date} | Acceptance date: {acceptance_date} | Production line: {production_line}'.format(**row)
                for row in operational) or _('No standard production sources; authorized financial preparation is reviewed separately.'),
            assigned_reviewer_id=reviewer.id,
            snapshot_fingerprint=digest, state='pending'))
        task(review, reviewer, _('Review production evidence'))
        return True

    @atomic
    def action_approve(self, partial_reason=''):
        authorize(self, ('manager',))
        if self.state == 'approved':
            return True
        if self.state != 'reviewed':
            raise ValidationError(_('Production review is required before manager approval.'))
        if self.env.uid in (self.submitted_by.id, self.reviewed_by.id):
            raise AccessError(_('Manager must differ from the submitter and production reviewer.'))
        review = self.review_ids.filtered(lambda r: r.state == 'confirmed' and r.revision_number == self.revision_number)
        if len(review) != 1 or review.snapshot_fingerprint != self.submitted_snapshot_hash or fingerprint(self._snapshot()) != self.submitted_snapshot_hash:
            raise ValidationError(_('Submitted evidence or review revision changed. Return the sheet for preparation.'))
        active = self._validate_sources()
        issues = self._exceptions(self._scope())
        if issues and not (partial_reason or '').strip():
            raise ValidationError(_('Unresolved exceptions require explicit partial approval justification.'))
        snapshot = dict(financial=self._snapshot(), supervisor_review=review.id, reviewer=review.reviewed_by.id,
            review_notes=review.review_notes, current_excluded_exceptions=issues, partial_reason=partial_reason.strip())
        with self.env.cr.savepoint():
            active._transition({'state': 'approved'})
            self._transition(dict(state='approved', approved_by=self.env.uid, approved_at=fields.Datetime.now(),
                approval_snapshot=canonical(snapshot), approval_snapshot_hash=fingerprint(snapshot),
                partial_approval_reason=partial_reason.strip(), unresolved_exception_count=len(issues), partial_approval_required=bool(issues)))
            self.sudo().activity_ids.action_done()
        return True

    @atomic
    def action_return_to_draft(self, reason):
        authorize(self, ('manager',))
        return self._return(reason)

    def _return(self, reason):
        reason = text_required(reason)
        if self.state not in ('submitted', 'reviewed'):
            raise ValidationError(_('Only submitted or reviewed sheets can be returned.'))
        self.review_ids.filtered(lambda r: r.state in ('pending', 'confirmed'))._transition({'state': 'superseded'})
        self.review_ids.sudo().activity_ids.action_done()
        self._transition(dict(state='draft', returned_by=self.env.uid, returned_at=fields.Datetime.now(),
            return_reason=text_required(reason), revision_number=self.revision_number + 1,
            submitted_snapshot_hash=False, approval_snapshot_hash=False))
        task(self, self.responsible_id, _('Earnings sheet returned for preparation'))
        return True

    def action_cancel(self, reason):
        authorize(self)
        if self.state == 'cancelled':
            return True
        reason = text_required(reason)
        if self.state == 'approved':
            raise ValidationError(_('Approved sheets cannot be cancelled.'))
        if self.state != 'draft' or self.prepared_by.id != self.env.uid:
            require_role(self.env, ('manager',))
        with self.env.cr.savepoint():
            self.allocation_ids.filtered(lambda a: a.state == 'reserved')._transition(dict(state='released',
                released_by=self.env.uid, released_at=fields.Datetime.now(), release_reason=reason))
            self.review_ids.filtered(lambda r: r.state in ('pending', 'confirmed'))._transition({'state': 'cancelled'})
            self.review_ids.sudo().activity_ids.action_done()
            self._transition(dict(state='cancelled', cancelled_by=self.env.uid, cancelled_at=fields.Datetime.now(), cancellation_reason=reason))
            self.sudo().activity_ids.action_done()
        return True

    def action_refresh(self, remove_allocation_ids=None, reason='', include_prior_unallocated=None):
        authorize(self)
        if self.state != 'draft':
            raise ValidationError(_('Return the sheet to draft before refreshing.'))
        with self.env.cr.savepoint():
            if include_prior_unallocated is False and self.allocation_ids.filtered(
                    lambda a:a.state == 'reserved' and a.is_prior_period and a.id not in (remove_allocation_ids or [])):
                raise ValidationError(_('Release the prior-period reservations with a reason before disabling their inclusion policy.'))
            if include_prior_unallocated is not None:
                self._transition({'include_prior_unallocated': bool(include_prior_unallocated)})
            removed = self.env['gt.gpr.earning.allocation'].browse(remove_allocation_ids or []).exists()
            removed.check_access('read')
            if any(a.sheet_id != self or a.state != 'reserved' for a in removed):
                raise ValidationError(_('Only this draft sheet reservations can be removed.'))
            if removed:
                removed._transition(dict(state='released', released_by=self.env.uid, released_at=fields.Datetime.now(), release_reason=text_required(reason)))
            earnings, adjustments, active = self._candidates(self._scope())
            self._reserve(earnings - removed.earning_entry_id, adjustments - removed.adjustment_id)
            self._recalculate()
            if not self.allocation_ids.filtered(lambda a: a.state == 'reserved'):
                raise ValidationError(_('Refresh cannot leave an empty sheet; cancel it instead.'))
            self._transition(dict(revision_number=self.revision_number + 1, submitted_snapshot_hash=False,
                refreshed_by=self.env.uid, refreshed_at=fields.Datetime.now()))
        return True

    def action_open_wizard(self, operation):
        self.ensure_one()
        self.check_access('read')
        if operation not in ('refresh', 'return', 'cancel'):
            raise ValidationError(_('Unknown sheet operation.'))
        return dict(type='ir.actions.act_window', res_model=f'gt.gpr.sheet.{operation}.wizard', view_mode='form', target='new',
            context=dict(default_sheet_id=self.id, default_company_id=self.company_id.id,
                default_include_prior_unallocated=self.include_prior_unallocated))

    def action_open_refresh(self):
        return self.action_open_wizard('refresh')

    def action_open_return(self):
        return self.action_open_wizard('return')

    def action_open_cancel(self):
        return self.action_open_wizard('cancel')

    def action_open_approval(self):
        self.ensure_one()
        self.check_access('read')
        require_role(self.env, ('manager',))
        return dict(type='ir.actions.act_window', res_model='gt.gpr.sheet.approve.wizard', view_mode='form', target='new',
            context=dict(default_sheet_id=self.id, default_company_id=self.company_id.id))

    def action_review(self):
        self.ensure_one()
        self.check_access('read')
        require_role(self.env, ('supervisor','manager'))
        review = self.review_ids.filtered(lambda r:r.state == 'pending' and r.assigned_reviewer_id.id == self.env.uid)
        review.ensure_one()
        return review.action_open_review()

    def action_view_earnings(self):
        return self.action_open_sources('earnings')

    def action_view_adjustments(self):
        return self.action_open_sources('adjustments')

    def action_view_disputes(self):
        return self.action_open_sources('disputes')

    def action_view_prior(self):
        return self.action_open_sources('prior')

    def action_view_supplementary(self):
        return self.action_open_sources('supplementary')

    def action_open_sources(self, kind):
        self.ensure_one()
        self.check_access('read')
        options = {'earnings': ('gt.gpr.earning.entry', [('id', 'in', self.allocation_ids.earning_entry_id.ids)]),
            'adjustments': ('gt.gpr.adjustment', [('id', 'in', self.adjustment_ids.ids)]),
            'disputes': ('gt.gpr.earnings.dispute', [('sheet_id', '=', self.id)]),
            'prior': ('gt.gpr.earning.allocation', [('sheet_id', '=', self.id), ('is_prior_period', '=', True)]),
            'supplementary': ('gt.gpr.sheet', [('original_sheet_id', '=', self.id)])}
        if kind not in options:
            raise ValidationError(_('Unknown source action.'))
        model, domain = options[kind]
        return dict(type='ir.actions.act_window', res_model=model, view_mode='list,form', domain=domain)
