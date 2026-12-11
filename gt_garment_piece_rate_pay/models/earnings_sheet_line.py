from odoo import api, fields, models
from .earning_entry import HistoricalMonetary
from .financial_common import check_monetary_grouping


class EarningsSheetLine(models.Model):
    _name = 'gt.gpr.sheet.line'
    _inherit = 'gt.gpr.immutable.evidence'
    _description = 'Historical Worker Earnings Summary'
    _check_company_auto = True
    _order = 'id'

    sheet_id = fields.Many2one('gt.gpr.sheet', required=True, index=True, check_company=True, ondelete='restrict')
    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='restrict')
    currency_id = fields.Many2one('res.currency', required=True, ondelete='restrict')
    worker_id = fields.Many2one('gt.gpr.worker', required=True, index=True, check_company=True, ondelete='restrict')
    employee_id = fields.Many2one('hr.employee', required=True, check_company=True, ondelete='restrict')
    worker_name_snapshot = fields.Char(required=True)
    worker_code_snapshot = fields.Char(required=True)
    accepted_quantity = fields.Integer()
    earning_entry_count = fields.Integer()
    adjustment_count = fields.Integer()
    standard_earnings = HistoricalMonetary()
    positive_adjustments = HistoricalMonetary()
    negative_adjustments = HistoricalMonetary()
    total_adjustments = HistoricalMonetary()
    total_earnings = HistoricalMonetary()
    prior_period_earnings = HistoricalMonetary()
    unresolved_exception_count = fields.Integer()
    allocation_ids = fields.One2many('gt.gpr.earning.allocation', 'sheet_line_id')
    _worker_unique = models.Constraint('UNIQUE(sheet_id, worker_id)', 'One worker summary per sheet is required.')

    @api.model
    def _read_group(self, domain, groupby=(), aggregates=(), having=(), offset=0, limit=None, order=None):
        check_monetary_grouping(self,domain,groupby,aggregates)
        return super()._read_group(domain,groupby,aggregates,having,offset,limit,order)
