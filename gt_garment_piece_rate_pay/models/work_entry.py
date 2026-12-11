from uuid import uuid4
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError
from .bundle import positive_integer, require_role, production_lock, clean_context, production_today


class WorkEntry(models.Model):
    _name = 'gt.gpr.work.entry'
    _description = 'Immutable Production Evidence'
    _order = 'recorded_at desc, id desc'
    _check_company_auto = True

    name = fields.Char(required=True, readonly=True, index=True)
    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='restrict')
    bundle_id = fields.Many2one('gt.gpr.bundle', required=True, check_company=True, index=True, ondelete='restrict')
    bundle_operation_id = fields.Many2one('gt.gpr.bundle.operation', required=True, check_company=True, index=True, ondelete='restrict')
    worker_id = fields.Many2one('gt.gpr.worker', required=True, check_company=True, index=True, ondelete='restrict')
    product_id = fields.Many2one('product.product', required=True, check_company=True, ondelete='restrict')
    operation_id = fields.Many2one('gt.gpr.operation', required=True, check_company=True, ondelete='restrict')
    production_line_id = fields.Many2one('gt.gpr.production.line', required=True, check_company=True, index=True, ondelete='restrict')
    production_order_id = fields.Many2one('mrp.production', check_company=True, ondelete='restrict')
    work_date = fields.Date(required=True, index=True)
    recorded_at = fields.Datetime(required=True, readonly=True)
    recorded_by = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict', index=True)
    completed_quantity = fields.Integer(required=True)
    submission_method = fields.Selection([('barcode_scan', 'Barcode Scan'), ('authorized_manual_entry', 'Authorized Manual Entry')], required=True)
    request_token = fields.Char(required=True, readonly=True, index=True)
    state = fields.Selection([('recorded', 'Recorded'), ('void', 'Void')], required=True, readonly=True, index=True)
    worker_name_snapshot = fields.Char(required=True)
    worker_code_snapshot = fields.Char(required=True)
    bundle_reference_snapshot = fields.Char(required=True)
    product_name_snapshot = fields.Char(required=True)
    operation_name_snapshot = fields.Char(required=True)
    operation_code_snapshot = fields.Char(required=True)
    production_line_snapshot = fields.Char(required=True)
    backdating_reason = fields.Text()
    void_reason = fields.Text(readonly=True)
    voided_by = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    voided_at = fields.Datetime(readonly=True)
    notes = fields.Text()
    _token_unique = models.Constraint('UNIQUE(company_id, request_token)', 'This request token has already been used.')
    _name_unique = models.Constraint('UNIQUE(company_id, name)', 'Production reference must be unique.')
    _quantity_positive = models.Constraint('CHECK(completed_quantity > 0)', 'Quantity must be positive.')
    _void_audit = models.Constraint("CHECK(state != 'void' OR (voided_by IS NOT NULL AND voided_at IS NOT NULL AND coalesce(length(trim(void_reason)), 0) > 0))", 'Voiding requires audit evidence.')

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError(_('Use the validated production submission workflow.'))

    def write(self, vals):
        raise AccessError(_('Production evidence is immutable. Use the authorized void workflow.'))

    def unlink(self):
        raise AccessError(_('Production evidence must be retained, including void entries.'))

    def copy(self, default=None):
        raise AccessError(_('Production evidence cannot be copied.'))

    @api.model
    def submit_production(self, company_id, worker_id, bundle_operation_id, completed_quantity,
                          request_token, work_date=None, submission_method='barcode_scan',
                          backdating_reason='', notes=''):
        with self.env.cr.savepoint():
            return self._submit_production(company_id, worker_id, bundle_operation_id, completed_quantity,
                request_token, work_date, submission_method, backdating_reason, notes)

    @api.model
    def _submit_production(self, company_id, worker_id, bundle_operation_id, completed_quantity,
                          request_token, work_date=None, submission_method='barcode_scan',
                          backdating_reason='', notes=''):
        """Public, restricted workflow. All relationships and audit values are derived.

        Narrow creation elevation is needed because operational users have read-only
        ledger ACLs. Source access and explicit roles are checked first; only this
        constructed payload enters ORM create. No caller-controlled context defaults.
        """
        require_role(self.env, ('operator', 'supervisor', 'manager'))
        if company_id not in self.env.companies.ids:
            raise AccessError(_('Select an enabled company.'))
        if submission_method not in ('barcode_scan', 'authorized_manual_entry'):
            raise ValidationError(_('Invalid submission method.'))
        if submission_method == 'authorized_manual_entry':
            require_role(self.env, ('supervisor', 'manager'))
        qty = positive_integer(completed_quantity)
        if not isinstance(request_token, str) or not request_token.strip() or len(request_token) > 128:
            raise ValidationError(_('A nonempty opaque request token is required.'))
        token = request_token.strip()
        try:
            day = fields.Date.to_date(work_date) if work_date else production_today(self)
        except (ValueError, TypeError):
            raise ValidationError(_('Invalid work date.')) from None
        reason = (backdating_reason or '').strip()
        worker = self.env['gt.gpr.worker'].browse(worker_id).exists()
        op = self.env['gt.gpr.bundle.operation'].browse(bundle_operation_id).exists()
        worker.ensure_one()
        op.ensure_one()
        worker.check_access('read')
        op.check_access('read')
        bundle = op.bundle_id
        bundle.check_access('read')
        if worker.company_id.id != company_id or op.company_id.id != company_id:
            raise AccessError(_('Production references must belong to the selected company.'))
        production_lock(self.env, [company_id])
        # Retry lookup occurs before mutable eligibility/capacity checks, but only
        # after authorization. Voided retries remain void, even for closed bundles.
        previous = self.search([('company_id', '=', company_id), ('request_token', '=', token)], limit=1)
        if previous:
            previous.check_access('read')
            if previous.recorded_by.id != self.env.uid:
                raise AccessError(_('This request token is unavailable.'))
            if (previous.worker_id != worker or previous.bundle_operation_id != op or previous.completed_quantity != qty
                    or previous.work_date != day or previous.submission_method != submission_method
                    or (previous.backdating_reason or '') != reason or (previous.notes or '') != (notes or '')):
                raise ValidationError(_('Request token conflict: submission data differs.'))
            return previous
        today = production_today(self)
        if day > today:
            raise ValidationError(_('Future production work dates are not permitted.'))
        if day < today:
            require_role(self.env, ('supervisor', 'manager'))
            if not reason:
                raise ValidationError(_('A backdating reason is required.'))
        if day < bundle.production_date:
            raise ValidationError(_('Work date cannot precede the bundle production date.'))
        if bundle.state != 'open' or not bundle.active:
            raise ValidationError(_('Bundle is not open for production.'))
        worker._ensure_production_eligible(op.operation_id)
        if worker.production_line_id != bundle.production_line_id or not bundle.production_line_id.active:
            raise ValidationError(_('Worker production line must match the bundle.'))
        if not bundle.product_id.active:
            raise ValidationError(_('Garment product is unavailable for new production.'))
        remaining = op.remaining_quantity
        if qty > remaining:
            raise ValidationError(_('Only %s pieces remain for this operation.', remaining))
        values = dict(company_id=company_id, bundle_id=bundle.id, bundle_operation_id=op.id,
            worker_id=worker.id, product_id=bundle.product_id.id, operation_id=op.operation_id.id,
            production_line_id=bundle.production_line_id.id, production_order_id=bundle.production_order_id.id or False,
            work_date=day, recorded_at=fields.Datetime.now(), recorded_by=self.env.uid,
            completed_quantity=qty, submission_method=submission_method, request_token=token, state='recorded',
            name=self.env['ir.sequence'].with_company(company_id).next_by_code('gt.gpr.work.entry') or 'GPR-P-' + uuid4().hex.upper(),
            worker_name_snapshot=worker.name, worker_code_snapshot=worker.worker_code,
            bundle_reference_snapshot=bundle.name, product_name_snapshot=bundle.product_id.display_name,
            operation_name_snapshot=op.operation_name_snapshot, operation_code_snapshot=op.operation_code_snapshot,
            production_line_snapshot=bundle.production_line_id.name, backdating_reason=reason, notes=notes or '',
            void_reason=False, voided_by=False, voided_at=False)
        entry = super(WorkEntry, clean_context(self).sudo()).create(values)
        entry.with_env(self.env)._after_production_recorded()
        op.invalidate_recordset()
        bundle.invalidate_recordset()
        return entry.with_env(self.env)

    def _after_production_recorded(self):
        """Protected extension point, called only on first validated recording."""
        return True

    def _check_void_eligible(self):
        """Phase 3/4 must extend before quality/earnings can reference production."""
        return True

    def action_void(self, reason):
        self.ensure_one()
        require_role(self.env, ('supervisor', 'manager'))
        self.check_access('read')
        if not isinstance(reason, str) or not reason.strip():
            raise ValidationError(_('A nonempty void reason is required.'))
        production_lock(self.env, self.company_id.ids)
        if self.state != 'recorded':
            raise UserError(_('This production entry has already been voided.'))
        if self.bundle_id.state != 'open':
            raise UserError(_('Reopen the bundle before voiding production.'))
        self._check_void_eligible()
        # Same narrow elevation as creation: no generic ledger write ACL granted.
        super(WorkEntry, self.sudo()).write({'state': 'void', 'void_reason': reason.strip(), 'voided_by': self.env.uid, 'voided_at': fields.Datetime.now()})
        self.bundle_operation_id.invalidate_recordset()
        self.bundle_id.invalidate_recordset()
        return True

    def action_void_wizard(self):
        self.ensure_one()
        require_role(self.env, ('supervisor', 'manager'))
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'name': _('Void Production Entry'), 'res_model': 'gt.gpr.work.entry.void.wizard', 'view_mode': 'form', 'target': 'new', 'context': {'default_work_entry_id': self.id}}


class PieceRateProduction(models.Model):
    _inherit = 'gt.gpr.rate'

    def _latest_recorded_work_date(self):
        self.ensure_one()
        self.check_access('read')
        domain = [('company_id', '=', self.company_id.id), ('operation_id', '=', self.operation_id.id),
                  ('state', '=', 'recorded'), ('work_date', '>=', self.date_start)]
        if self.worker_id:
            domain.append(('worker_id', '=', self.worker_id.id))
        if self.product_id:
            domain.append(('product_id', '=', self.product_id.id))
        if self.date_end:
            domain.append(('work_date', '<=', self.date_end))
        latest = self.env['gt.gpr.work.entry'].search(domain, order='work_date desc', limit=1)
        return max(filter(None, [super()._latest_recorded_work_date(), latest.work_date]), default=None)
