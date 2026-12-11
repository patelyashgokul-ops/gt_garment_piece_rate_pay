import math
from uuid import uuid4
from odoo import api, fields, models, _
from .quality_common import source_values


class RateSnapshot(models.Model):
    _name = 'gt.gpr.rate.snapshot'
    _inherit = 'gt.gpr.immutable.evidence'
    _description = 'Immutable Historical Piece Rate'
    _check_company_auto = True

    name = fields.Char(required=True)
    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='restrict')
    work_entry_id = fields.Many2one('gt.gpr.work.entry', required=True, index=True, check_company=True, ondelete='restrict')
    worker_id = fields.Many2one('gt.gpr.worker', required=True, check_company=True, ondelete='restrict')
    product_id = fields.Many2one('product.product', required=True, check_company=True, ondelete='restrict')
    operation_id = fields.Many2one('gt.gpr.operation', required=True, check_company=True, ondelete='restrict')
    work_date = fields.Date(required=True)
    rate_id = fields.Many2one('gt.gpr.rate', required=True, check_company=True, ondelete='restrict')
    rate_amount_snapshot = fields.Float(required=True, digits=(20, 6))
    rate_basis_qty_snapshot = fields.Integer(required=True)
    currency_id = fields.Many2one('res.currency', required=True, ondelete='restrict')
    currency_rounding_snapshot = fields.Float(required=True)
    rate_scope_snapshot = fields.Char(required=True)
    agreement_reference_snapshot = fields.Char(required=True)
    resolved_at = fields.Datetime(required=True)
    resolved_by = fields.Many2one('res.users', required=True, ondelete='restrict')
    resolution_method = fields.Selection([(s, s.replace('_', ' ').title()) for s in ('production_recording', 'historical_resolution')], required=True)
    state = fields.Selection([('valid', 'Valid')], required=True, default='valid')
    _entry_unique = models.Constraint('UNIQUE(work_entry_id)', 'Only one authoritative snapshot per production entry.')
    _rate_valid = models.Constraint('CHECK(rate_amount_snapshot > 0 AND rate_basis_qty_snapshot IN (1,10,100) AND currency_rounding_snapshot > 0)', 'Invalid historical rate parameters.')

    @api.model
    def _resolve_for_entry(self, entry, method, actor):
        """Caller has validated source and acquired the shared production guard."""
        snapshot = self.sudo().search([('work_entry_id', '=', entry.id)], limit=1)
        if snapshot:
            return snapshot
        result = self.env['gt.gpr.rate'].sudo()._resolve_rate(entry.company_id, entry.worker_id,
                                  entry.product_id, entry.operation_id, entry.work_date)
        if result['status'] != 'ok':
            self.env['gt.gpr.exception']._raise_condition(entry, result['status'],
                _('No single approved historical rate is available for the original worker, product, operation and work date. Use the approved agreement process, then resolve with documented evidence.'))
            return self.browse()
        rate = result['rate']
        if (rate.company_id != entry.company_id or rate.currency_id != entry.company_id.currency_id
                or not math.isfinite(rate.rate_amount) or rate.rate_amount <= 0
                or rate.rate_basis_qty not in (1, 10, 100) or not rate.agreement_reference
                or not math.isfinite(rate.currency_id.rounding) or rate.currency_id.rounding <= 0
                or not math.isfinite(rate.rate_amount * entry.completed_quantity / rate.rate_basis_qty)):
            self.env['gt.gpr.exception']._raise_condition(entry, 'invalid_rate_configuration',
                _('The eligible historical agreement has invalid currency, basis or approval evidence.'))
            return self.browse()
        vals = {key: value for key, value in source_values(entry).items() if key in self._fields}
        vals.update(name='GPR-S/' + uuid4().hex, rate_id=rate.id, rate_amount_snapshot=rate.rate_amount,
                    rate_basis_qty_snapshot=rate.rate_basis_qty, currency_id=rate.currency_id.id,
                    currency_rounding_snapshot=rate.currency_id.rounding,
                    rate_scope_snapshot=('worker' if rate.worker_id else 'all workers') + '/' + ('product' if rate.product_id else 'all products'),
                    agreement_reference_snapshot=rate.agreement_reference,
                    resolved_at=fields.Datetime.now(), resolved_by=actor, resolution_method=method, state='valid')
        return self._generate(vals)
