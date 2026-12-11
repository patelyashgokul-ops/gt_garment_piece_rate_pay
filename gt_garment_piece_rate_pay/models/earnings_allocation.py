from odoo import api, fields, models
from .earning_entry import HistoricalMonetary
from .financial_common import check_monetary_grouping


class EarningAllocation(models.Model):
    _name = 'gt.gpr.earning.allocation'
    _inherit = 'gt.gpr.immutable.evidence'
    _description = 'Whole-source Earnings Allocation History'
    _check_company_auto = True
    _order = 'id'

    name = fields.Char(required=True)
    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='restrict')
    currency_id = fields.Many2one('res.currency', required=True, ondelete='restrict')
    sheet_id = fields.Many2one('gt.gpr.sheet', required=True, index=True, check_company=True, ondelete='restrict')
    sheet_line_id = fields.Many2one('gt.gpr.sheet.line', required=True, check_company=True, ondelete='restrict')
    worker_id = fields.Many2one('gt.gpr.worker', required=True, index=True, check_company=True, ondelete='restrict')
    source_type = fields.Selection([('standard_earning', 'Standard Earning'), ('financial_adjustment', 'Financial Adjustment')], required=True)
    earning_entry_id = fields.Many2one('gt.gpr.earning.entry', index=True, check_company=True, ondelete='restrict')
    adjustment_id = fields.Many2one('gt.gpr.adjustment', index=True, check_company=True, ondelete='restrict')
    source_reference_snapshot = fields.Char(required=True)
    work_date_snapshot = fields.Date()
    acceptance_date_snapshot = fields.Date()
    earning_date_snapshot = fields.Date(required=True)
    product_name_snapshot = fields.Char()
    operation_name_snapshot = fields.Char()
    bundle_reference_snapshot = fields.Char()
    accepted_quantity_snapshot = fields.Integer()
    rate_amount_snapshot = fields.Float(digits=(20, 6))
    rate_basis_qty_snapshot = fields.Integer()
    amount_snapshot = HistoricalMonetary(required=True)
    is_prior_period = fields.Boolean()
    allocated_by = fields.Many2one('res.users', required=True, ondelete='restrict')
    allocated_at = fields.Datetime(required=True)
    released_by = fields.Many2one('res.users', ondelete='restrict')
    released_at = fields.Datetime()
    release_reason = fields.Text()
    state = fields.Selection([(s, s.title()) for s in ('reserved', 'approved', 'released')], required=True, index=True)
    _source_check = models.Constraint("CHECK((source_type='standard_earning' AND earning_entry_id IS NOT NULL AND adjustment_id IS NULL) OR (source_type='financial_adjustment' AND adjustment_id IS NOT NULL AND earning_entry_id IS NULL))", 'Exactly one matching source is required.')

    @api.private
    def init(self):
        # Idempotent partial indexes preserve released history. Existing conflicts
        # deliberately stop upgrade; historical records are never deleted.
        for column in ('earning_entry_id', 'adjustment_id'):
            self.env.cr.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS gt_gpr_allocation_active_{column} ON gt_gpr_earning_allocation ({column}) WHERE state IN ('reserved', 'approved')")

    @api.model
    def _read_group(self, domain, groupby=(), aggregates=(), having=(), offset=0, limit=None, order=None):
        check_monetary_grouping(self,domain,groupby,aggregates)
        return super()._read_group(domain,groupby,aggregates,having,offset,limit,order)


class EarningAvailability(models.Model):
    _inherit = 'gt.gpr.earning.entry'

    allocation_ids = fields.One2many('gt.gpr.earning.allocation', 'earning_entry_id')
    allocation_status = fields.Selection([('available', 'Available'), ('reserved', 'Reserved'),
        ('included_in_approved_sheet', 'Included in Approved Sheet')], compute='_compute_allocation', search='_search_allocation')
    current_sheet_id = fields.Many2one('gt.gpr.sheet', compute='_compute_allocation')
    approved_sheet_id = fields.Many2one('gt.gpr.sheet', compute='_compute_allocation')
    allocated_at = fields.Datetime(compute='_compute_allocation')
    approval_date = fields.Datetime(compute='_compute_allocation')

    @api.depends('allocation_ids.state', 'allocation_ids.sheet_id.state')
    def _compute_allocation(self):
        for rec in self:
            active = rec.allocation_ids.filtered(lambda a: a.state != 'released')[:1]
            rec.allocation_status = ('included_in_approved_sheet' if active.state == 'approved' else 'reserved') if active else 'available'
            rec.current_sheet_id = active.sheet_id
            rec.approved_sheet_id = active.sheet_id if active.state == 'approved' else False
            rec.allocated_at = active.allocated_at
            rec.approval_date = active.sheet_id.approved_at if active.state == 'approved' else False

    @api.model
    def _search_allocation(self, operator, value):
        if operator not in ('=', '!=', 'in', 'not in'):
            return NotImplemented
        values = [value] if isinstance(value, str) else value
        mapping = {'reserved':'reserved', 'included_in_approved_sheet':'approved'}
        states = [mapping[v] for v in values if v in mapping]
        positive = operator in ('=', 'in')
        if 'available' in values:
            excluded = [s for s in ('reserved','approved') if s not in states]
            return [('allocation_ids', 'not any' if positive else 'any', [('state','in',excluded)])]
        return [('allocation_ids', 'any' if positive else 'not any', [('state','in',states)])]
