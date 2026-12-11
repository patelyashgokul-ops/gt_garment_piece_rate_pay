from decimal import Decimal
from uuid import uuid4
from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools.float_utils import float_round, float_repr
from .quality_common import source_values


class HistoricalMonetary(fields.Monetary):
    """Amount is already rounded by the immutable snapshot, not today's currency.

    Standard Monetary rounds again using live res.currency on cache/storage. Keep
    its numeric storage, currency metadata, export and aggregation semantics while
    preserving the server-calculated historical allocation exactly.
    """
    def convert_to_column_insert(self, value, record, values=None, validate=True):
        return str(Decimal(str(value or 0)))

    def convert_to_cache(self, value, records, validate=True):
        return float(value or 0)


class EarningEntry(models.Model):
    _name = 'gt.gpr.earning.entry'
    _inherit = 'gt.gpr.immutable.evidence'
    _description = 'Append-only Standard Operation Earnings'
    _check_company_auto = True
    _order = 'earning_date desc, id desc'

    name = fields.Char(required=True)
    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='restrict')
    currency_id = fields.Many2one('res.currency', required=True, ondelete='restrict')
    worker_id = fields.Many2one('gt.gpr.worker', required=True, index=True, check_company=True, ondelete='restrict')
    work_entry_id = fields.Many2one('gt.gpr.work.entry', required=True, index=True, check_company=True, ondelete='restrict')
    bundle_id = fields.Many2one('gt.gpr.bundle', required=True, check_company=True, ondelete='restrict')
    bundle_operation_id = fields.Many2one('gt.gpr.bundle.operation', required=True, check_company=True, ondelete='restrict')
    product_id = fields.Many2one('product.product', required=True, check_company=True, ondelete='restrict')
    operation_id = fields.Many2one('gt.gpr.operation', required=True, check_company=True, ondelete='restrict')
    production_line_id = fields.Many2one('gt.gpr.production.line', required=True, check_company=True, ondelete='restrict')
    production_order_id = fields.Many2one('mrp.production', check_company=True, ondelete='restrict')
    rate_snapshot_id = fields.Many2one('gt.gpr.rate.snapshot', required=True, check_company=True, index=True, ondelete='restrict')
    rate_id = fields.Many2one('gt.gpr.rate', required=True, check_company=True, ondelete='restrict')
    source_quality_review_id = fields.Many2one('gt.gpr.quality.review', check_company=True, ondelete='restrict')
    source_rework_id = fields.Many2one('gt.gpr.rework', check_company=True, ondelete='restrict')
    source_type = fields.Selection([('initial_acceptance', 'Initial Acceptance'), ('rework_recovery', 'Rework Recovery')], required=True)
    source_event_key = fields.Char(required=True, index=True)
    event_sequence = fields.Integer(required=True)
    work_date = fields.Date(required=True, index=True)
    acceptance_date = fields.Date(required=True)
    earning_date = fields.Date(required=True, index=True)
    accepted_quantity = fields.Integer(required=True)
    cumulative_accepted_quantity = fields.Integer(required=True)
    rate_amount_snapshot = fields.Float(required=True, digits=(20, 6))
    rate_basis_qty_snapshot = fields.Integer(required=True)
    unrounded_amount = fields.Float(required=True, digits=(24, 12))
    rounding_adjustment = fields.Float(required=True, digits=(24, 12))
    amount = HistoricalMonetary(required=True)
    created_at = fields.Datetime(required=True)
    created_by = fields.Many2one('res.users', required=True, ondelete='restrict')
    state = fields.Selection([('available', 'Available')], required=True, default='available')
    _source_unique = models.Constraint('UNIQUE(source_event_key)', 'Acceptance event has already been credited.')
    _sequence_unique = models.Constraint('UNIQUE(work_entry_id, event_sequence)', 'Credit sequence must be unique.')
    _source_check = models.Constraint("CHECK((source_type='initial_acceptance' AND source_quality_review_id IS NOT NULL AND source_rework_id IS NULL) OR (source_type='rework_recovery' AND source_rework_id IS NOT NULL AND source_quality_review_id IS NULL))", 'Exactly one matching acceptance source is required.')
    _positive = models.Constraint('CHECK(accepted_quantity > 0 AND cumulative_accepted_quantity >= accepted_quantity AND amount >= 0)', 'Invalid standard earning quantities or amount.')

    @api.model
    def _read_group(self, domain, groupby=(), aggregates=(), having=(), offset=0, limit=None, order=None):
        monetary = any(spec.startswith('amount:') and spec.split(':', 1)[1] not in ('count', 'count_distinct') for spec in aggregates)
        if monetary and not {'company_id', 'currency_id'}.intersection(groupby):
            currencies = super()._read_group(domain, groupby=['currency_id'], aggregates=['__count'])
            if len(currencies) > 1:
                raise ValidationError(self.env._('Group monetary totals by company or currency. Mixed-currency earnings cannot be combined.'))
        return super()._read_group(domain, groupby, aggregates, having, offset, limit, order)

    @api.model
    def _credit_event(self, entry, snapshot, event, source_type, earning_date, actor):
        ledger = self.sudo()
        key = f'{event._name}:{event.id}'
        if ledger.search_count([('source_event_key', '=', key)]):
            return
        previous = ledger.search([('work_entry_id', '=', entry.id)], order='event_sequence')
        cumulative = sum(previous.mapped('accepted_quantity')) + event.accepted_quantity
        if cumulative > entry.accepted_quantity or cumulative > entry.completed_quantity:
            raise ValidationError('Credited quantity exceeds confirmed acceptance.')
        rate = Decimal(str(snapshot.rate_amount_snapshot))
        basis = snapshot.rate_basis_qty_snapshot
        raw = Decimal(event.accepted_quantity) * rate / basis
        increment = Decimal(str(snapshot.currency_rounding_snapshot)).normalize()
        digits = max(0, -increment.as_tuple().exponent)
        rounded = float_round(float(Decimal(cumulative) * rate / basis),
                              precision_rounding=snapshot.currency_rounding_snapshot, rounding_method='HALF-UP')
        # Match Monetary's fixed-decimal serialization with historical precision,
        # stripping binary tails such as 0.15000000000000002 before allocation.
        target = Decimal(float_repr(rounded, digits))
        amount = target - sum((Decimal(str(p.amount)) for p in previous), Decimal(0))
        if amount < 0:
            raise ValidationError('Historical standard credit cannot be negative.')
        timestamp = event.confirmed_at if source_type == 'initial_acceptance' else event.inspected_at
        # Acceptance business date belongs to the original confirming actor.
        inspector = event.confirmed_by if source_type == 'initial_acceptance' else event.inspected_by
        acceptance_day = fields.Date.context_today(event.with_context(tz=inspector.tz or 'UTC'), timestamp=timestamp)
        vals = source_values(entry)
        vals.update(name=self.env['ir.sequence'].with_company(entry.company_id).next_by_code(self._name) or 'GPR-E/' + uuid4().hex,
            currency_id=snapshot.currency_id.id, rate_snapshot_id=snapshot.id, rate_id=snapshot.rate_id.id,
            production_order_id=entry.production_order_id.id or False,
            source_type=source_type, source_event_key=key, event_sequence=len(previous) + 1,
            source_quality_review_id=event.id if source_type == 'initial_acceptance' else False,
            source_rework_id=event.id if source_type == 'rework_recovery' else False,
            acceptance_date=acceptance_day, earning_date=earning_date or acceptance_day,
            accepted_quantity=event.accepted_quantity, cumulative_accepted_quantity=cumulative,
            rate_amount_snapshot=snapshot.rate_amount_snapshot, rate_basis_qty_snapshot=basis,
            unrounded_amount=float(raw), rounding_adjustment=float(amount - raw), amount=float(amount),
            created_at=fields.Datetime.now(), created_by=actor, state='available')
        ledger._generate(vals)
