from calendar import monthrange
from datetime import timedelta
from uuid import uuid4
from odoo import api, fields, models
from ..models.bundle import production_today
from ..models.earnings_sheet import PERIODS, SHEET_TYPES


class SheetGenerateWizard(models.TransientModel):
    _name = 'gt.gpr.sheet.generate.wizard'
    _description = 'Preview and Generate Earnings Sheet'
    _check_company_auto = True

    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company)
    currency_id = fields.Many2one('res.currency', related='company_id.currency_id')
    period_type = fields.Selection(PERIODS, required=True, default='daily')
    date_start = fields.Date(required=True, default=lambda s: production_today(s))
    date_end = fields.Date(required=True, default=lambda s: production_today(s))
    worker_ids = fields.Many2many('gt.gpr.worker', check_company=True, domain="[('company_id', '=', company_id)]")
    production_line_ids = fields.Many2many('gt.gpr.production.line', check_company=True, domain="[('company_id', '=', company_id)]")
    include_prior_unallocated = fields.Boolean()
    include_approved_adjustments = fields.Boolean(default=True)
    sheet_type = fields.Selection(SHEET_TYPES, required=True, default='regular')
    original_sheet_id = fields.Many2one('gt.gpr.sheet', check_company=True, domain="[('company_id', '=', company_id), ('state', '=', 'approved')]")
    candidate_worker_count = fields.Integer(compute='_compute_preview')
    candidate_earning_count = fields.Integer(compute='_compute_preview')
    candidate_adjustment_count = fields.Integer(compute='_compute_preview')
    reserved_source_count = fields.Integer(compute='_compute_preview')
    approved_source_count = fields.Integer(compute='_compute_preview')
    prior_period_entry_count = fields.Integer(compute='_compute_preview')
    unresolved_exception_count = fields.Integer(compute='_compute_preview')
    estimated_standard_earnings = fields.Monetary(compute='_compute_preview')
    estimated_adjustment_amount = fields.Monetary(compute='_compute_preview')
    estimated_total_earnings = fields.Monetary(compute='_compute_preview')
    request_token = fields.Char(required=True, default=lambda s: uuid4().hex)

    def _values(self):
        self.ensure_one()
        return {k: self[k].ids if k in ('worker_ids', 'production_line_ids') else self[k].id if k in ('company_id', 'original_sheet_id') else self[k]
            for k in ('company_id', 'period_type', 'date_start', 'date_end', 'worker_ids', 'production_line_ids',
                      'include_prior_unallocated', 'include_approved_adjustments', 'sheet_type', 'original_sheet_id')}

    @api.onchange('period_type', 'date_start')
    def _onchange_period(self):
        if not self.date_start:
            return
        if self.period_type == 'daily':
            self.date_end = self.date_start
        elif self.period_type == 'weekly':
            self.date_start -= timedelta(days=self.date_start.weekday())
            self.date_end = self.date_start + timedelta(days=6)
        elif self.period_type == 'monthly':
            self.date_start = self.date_start.replace(day=1)
            self.date_end = self.date_start.replace(day=monthrange(self.date_start.year, self.date_start.month)[1])

    @api.depends('company_id', 'period_type', 'date_start', 'date_end', 'worker_ids', 'production_line_ids',
                 'include_prior_unallocated', 'include_approved_adjustments', 'sheet_type', 'original_sheet_id')
    def _compute_preview(self):
        keys = ('candidate_worker_count', 'candidate_earning_count', 'candidate_adjustment_count', 'reserved_source_count',
            'approved_source_count', 'prior_period_entry_count', 'unresolved_exception_count', 'estimated_standard_earnings',
            'estimated_adjustment_amount', 'estimated_total_earnings')
        for rec in self:
            result = rec.env['gt.gpr.sheet'].preview(rec._values()) if rec.company_id and rec.date_start and rec.date_end else {}
            for key in keys:
                rec[key] = result.get(key, 0)

    def action_generate(self):
        self.ensure_one()
        self.check_access('read')
        sheet = self.env['gt.gpr.sheet'].generate_sheet(self._values(), self.request_token)
        return dict(type='ir.actions.act_window', res_model='gt.gpr.sheet', res_id=sheet.id, view_mode='form')
