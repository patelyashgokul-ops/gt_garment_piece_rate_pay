from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from .bundle import require_role, production_today
from .quality_common import FINANCIAL, source_entry
from .exception import RATE_ISSUES
from .earning_entry import HistoricalMonetary


class WorkEntryQuality(models.Model):
    _inherit = 'gt.gpr.work.entry'

    quality_review_ids = fields.One2many('gt.gpr.quality.review', 'work_entry_id')
    rework_ids = fields.One2many('gt.gpr.rework', 'work_entry_id')
    accepted_quantity = fields.Integer(compute='_compute_quality')
    rejected_quantity = fields.Integer(compute='_compute_quality')
    pending_quality_quantity = fields.Integer(compute='_compute_quality')
    initial_accepted_quantity = fields.Integer(compute='_compute_quality')
    recovered_accepted_quantity = fields.Integer(compute='_compute_quality')
    open_rework_quantity = fields.Integer(compute='_compute_quality')
    available_rework_quantity = fields.Integer(compute='_compute_quality')
    quality_progress = fields.Float(compute='_compute_quality')
    quality_state = fields.Selection([(s, s.replace('_', ' ').title()) for s in ('pending', 'partially_reviewed', 'accepted', 'rejected', 'mixed', 'void')], compute='_compute_quality')
    last_quality_review_at = fields.Datetime(compute='_compute_quality')
    quality_review_count = fields.Integer(compute='_compute_quality')
    rework_count = fields.Integer(compute='_compute_quality')
    rate_snapshot_ids = fields.One2many('gt.gpr.rate.snapshot', 'work_entry_id', groups=FINANCIAL)
    earning_entry_ids = fields.One2many('gt.gpr.earning.entry', 'work_entry_id', groups=FINANCIAL)
    exception_ids = fields.One2many('gt.gpr.exception', 'work_entry_id', groups=FINANCIAL)
    credited_quantity = fields.Integer(compute='_compute_financial', groups=FINANCIAL)
    earning_entry_count = fields.Integer(compute='_compute_financial', groups=FINANCIAL)
    exception_count = fields.Integer(compute='_compute_financial', groups=FINANCIAL)
    uncredited_accepted_quantity = fields.Integer(compute='_compute_financial', groups=FINANCIAL)
    currency_id = fields.Many2one(related='company_id.currency_id', groups=FINANCIAL)
    calculated_earnings = HistoricalMonetary(compute='_compute_financial', groups=FINANCIAL)
    earnings_state = fields.Selection([('unresolved', 'Unresolved'), ('resolved', 'Resolved'), ('void', 'Void')], compute='_compute_financial', groups=FINANCIAL)

    @api.depends('state', 'completed_quantity', 'quality_review_ids.state', 'quality_review_ids.accepted_quantity',
                 'quality_review_ids.rejected_quantity', 'quality_review_ids.confirmed_at',
                 'rework_ids.state', 'rework_ids.accepted_quantity', 'rework_ids.requested_quantity')
    def _compute_quality(self):
        # Prefetch relational records across the batch; never query once per field.
        for rec in self:
            reviews = rec.quality_review_ids.filtered(lambda r: r.state == 'confirmed')
            attempts = rec.rework_ids
            initial = sum(reviews.mapped('accepted_quantity'))
            recovered = sum(attempts.filtered(lambda r: r.state == 'inspected').mapped('accepted_quantity'))
            rejected = sum(reviews.mapped('rejected_quantity')) - recovered
            pending = rec.completed_quantity - initial - recovered - rejected if rec.state != 'void' else 0
            reserved = sum(attempts.filtered(lambda r: r.state in ('assigned', 'completed')).mapped('requested_quantity'))
            rec.initial_accepted_quantity = initial
            rec.recovered_accepted_quantity = recovered
            rec.accepted_quantity = initial + recovered
            rec.rejected_quantity = rejected
            rec.pending_quality_quantity = pending
            rec.open_rework_quantity = reserved
            rec.available_rework_quantity = rejected - reserved
            rec.quality_progress = (1 - pending / rec.completed_quantity) * 100 if rec.state != 'void' else 0
            rec.quality_state = ('void' if rec.state == 'void' else 'pending' if pending == rec.completed_quantity
                else 'partially_reviewed' if pending else 'accepted' if not rejected else 'rejected' if not initial + recovered else 'mixed')
            rec.last_quality_review_at = max(reviews.mapped('confirmed_at'), default=False)
            rec.quality_review_count = len(rec.quality_review_ids)
            rec.rework_count = len(attempts)

    @api.depends('earning_entry_ids.amount', 'earning_entry_ids.accepted_quantity', 'accepted_quantity', 'rate_snapshot_ids', 'state', 'exception_ids')
    def _compute_financial(self):
        for rec in self:
            rec.credited_quantity = sum(rec.earning_entry_ids.mapped('accepted_quantity'))
            rec.earning_entry_count = len(rec.earning_entry_ids)
            rec.exception_count = len(rec.exception_ids)
            rec.uncredited_accepted_quantity = rec.accepted_quantity - rec.credited_quantity
            rec.calculated_earnings = sum(rec.earning_entry_ids.mapped('amount'))
            rec.earnings_state = 'void' if rec.state == 'void' else 'resolved' if rec.rate_snapshot_ids and not rec.uncredited_accepted_quantity else 'unresolved'

    def _after_production_recorded(self):
        super()._after_production_recorded()
        self.env['gt.gpr.rate.snapshot']._resolve_for_entry(self, 'production_recording', self.env.uid)
        return True

    def _credit_acceptances(self, earning_date=None):
        """Private orchestration; caller already authorized and holds company guard.

        Quality never resolves a historical missing rate implicitly. A manager must
        document deferred resolution; technical errors propagate and roll back.
        """
        self.ensure_one()
        entry = self.sudo()
        snapshot = self.env['gt.gpr.rate.snapshot'].sudo().search([('work_entry_id', '=', self.id)], limit=1)
        if not snapshot:
            self.env['gt.gpr.exception']._raise_condition(self, 'historical_rate_resolution_required',
                _('Historical rate snapshot is unavailable. Accepted pieces remain financially unresolved until a manager documents historical resolution.'))
            return False
        events = [(r.confirmed_at, 'initial_acceptance', r.id, r) for r in entry.quality_review_ids if r.state == 'confirmed' and r.accepted_quantity]
        events += [(r.inspected_at, 'rework_recovery', r.id, r) for r in entry.rework_ids if r.state == 'inspected' and r.accepted_quantity]
        credited = set(self.env['gt.gpr.earning.entry'].sudo().search([('work_entry_id', '=', self.id)]).mapped('source_event_key'))
        for timestamp, source_type, event_id, event in sorted(events, key=lambda item: item[:3]):
            if f'{event._name}:{event.id}' in credited:
                continue
            self.env['gt.gpr.earning.entry']._credit_event(entry, snapshot, event, source_type, earning_date, self.env.uid)
        self.invalidate_recordset()
        return True

    def action_resolve_rate(self, evidence, reference=''):
        self.ensure_one()
        require_role(self.env, ('manager',))
        self.check_access('read')
        if not isinstance(evidence, str) or not evidence.strip():
            raise ValidationError(_('Document historical resolution evidence.'))
        source_entry(self.env, self.id)
        with self.env.cr.savepoint():
            snapshot = self.env['gt.gpr.rate.snapshot']._resolve_for_entry(self, 'historical_resolution', self.env.uid)
            if not snapshot:
                return False
            self._credit_acceptances(earning_date=production_today(self))
            if self.sudo().uncredited_accepted_quantity:
                raise ValidationError(_('Some accepted events remain uncredited.'))
            issues = self.env['gt.gpr.exception'].search([('work_entry_id', '=', self.id), ('exception_type', 'in', RATE_ISSUES), ('state', '!=', 'resolved')])
            issues._mark_resolved(evidence, reference, self.env.uid)
        return True

    def _check_void_eligible(self):
        super()._check_void_eligible()
        evidence = self.sudo()
        if (evidence.quality_review_ids.filtered(lambda r: r.state == 'confirmed')
                or evidence.rework_ids.filtered(lambda r: r.state != 'cancelled') or evidence.earning_entry_ids):
            raise ValidationError(_('Confirmed quality, rework or earnings prevent voiding this evidence.'))
        evidence.quality_review_ids.filtered(lambda r: r.state == 'draft')._transition({'state': 'cancelled'})
        return True

    def action_quality_review(self):
        self.ensure_one()
        require_role(self.env, ('quality', 'manager'))
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'res_model': 'gt.gpr.quality.review.wizard', 'view_mode': 'form', 'target': 'new', 'context': {'default_work_entry_id': self.id, 'default_company_id': self.company_id.id}}

    def action_quality_records(self, target='quality'):
        self.ensure_one()
        self.check_access('read')
        targets = {'quality': 'gt.gpr.quality.review', 'rework': 'gt.gpr.rework', 'earnings': 'gt.gpr.earning.entry', 'exceptions': 'gt.gpr.exception'}
        if target not in targets:
            raise ValidationError(_('Invalid related evidence type.'))
        model = targets[target]
        self.env[model].check_access('read')
        return {'type': 'ir.actions.act_window', 'res_model': model, 'view_mode': 'list,form', 'domain': [('work_entry_id', '=', self.id)]}

    def action_rework_records(self):
        return self.action_quality_records('rework')

    def action_earning_records(self):
        return self.action_quality_records('earnings')

    def action_exception_records(self):
        return self.action_quality_records('exceptions')


class BundleQuality(models.Model):
    _inherit = 'gt.gpr.bundle'

    accepted_operation_pieces = fields.Integer(compute='_compute_quality_totals')
    rejected_operation_pieces = fields.Integer(compute='_compute_quality_totals')
    pending_operation_pieces = fields.Integer(compute='_compute_quality_totals')
    open_rework_operation_pieces = fields.Integer(compute='_compute_quality_totals')
    quality_review_count = fields.Integer(compute='_compute_quality_totals')
    rework_count = fields.Integer(compute='_compute_quality_totals')

    @api.depends('work_entry_ids.accepted_quantity', 'work_entry_ids.rejected_quantity', 'work_entry_ids.pending_quality_quantity', 'work_entry_ids.open_rework_quantity', 'work_entry_ids.quality_review_ids', 'work_entry_ids.rework_ids')
    def _compute_quality_totals(self):
        for rec in self:
            entries = rec.work_entry_ids.filtered(lambda e: e.state == 'recorded')
            rec.quality_review_count = len(entries.quality_review_ids)
            rec.rework_count = len(entries.rework_ids)
            for field, source in (('accepted_operation_pieces', 'accepted_quantity'), ('rejected_operation_pieces', 'rejected_quantity'), ('pending_operation_pieces', 'pending_quality_quantity'), ('open_rework_operation_pieces', 'open_rework_quantity')):
                rec[field] = sum(entries.mapped(source))

    def _quality_action(self, target):
        self.ensure_one()
        self.check_access('read')
        models_by_target = {'quality': 'gt.gpr.quality.review', 'rework': 'gt.gpr.rework', 'earnings': 'gt.gpr.earning.entry', 'exceptions': 'gt.gpr.exception'}
        model = models_by_target[target]
        self.env[model].check_access('read')
        return {'type': 'ir.actions.act_window', 'res_model': model, 'view_mode': 'list,form', 'domain': [('bundle_id', '=', self.id)]}

    def action_quality_records(self):
        return self._quality_action('quality')

    def action_rework_records(self):
        return self._quality_action('rework')

    def action_earning_records(self):
        return self._quality_action('earnings')

    def action_exception_records(self):
        return self._quality_action('exceptions')
