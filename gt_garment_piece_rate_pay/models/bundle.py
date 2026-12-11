from uuid import uuid4
from decimal import Decimal, InvalidOperation

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError, UserError


def positive_integer(value):
    try:
        number = Decimal(str(value))
        if isinstance(value, bool) or not number.is_finite() or number <= 0 or number != number.to_integral_value() or number > 2147483647:
            raise ValueError()
        return int(number)
    except (InvalidOperation, ValueError, TypeError):
        raise ValidationError(_('Quantity must be a positive whole number.')) from None


def require_role(env, roles):
    if not any(env.user.has_group('gt_garment_piece_rate_pay.group_' + role) for role in roles):
        raise AccessError(env._('Your garment production role does not permit this action.'))


def clean_context(record):
    return record.with_context({k: v for k, v in record.env.context.items() if not k.startswith('default_')})


def production_today(record):
    # RPC context timezone is user-controlled. Business authorization uses the
    # authenticated user's configured timezone, falling back to UTC.
    return fields.Date.context_today(record.with_context(tz=record.env.user.tz or 'UTC'))


def production_lock(env, companies):
    """Same sorted revision guard as rate retirement; let Odoo retry stale snapshots.

    Company-level serialization deliberately also serializes lifecycle and voids.
    No business writes use SQL. Never catch SerializationFailure in this layer.
    """
    for company in sorted(set(companies)):
        if company not in env.companies.ids:
            raise AccessError(_('Select an enabled company.'))
        env.cr.execute('''INSERT INTO gt_gpr_rate_guard(company_id, revision)
            VALUES (%s, 1) ON CONFLICT (company_id)
            DO UPDATE SET revision = gt_gpr_rate_guard.revision + 1''', [company])
    env.invalidate_all()


class Bundle(models.Model):
    _name = 'gt.gpr.bundle'
    _inherit = ['gt.gpr.master.mixin', 'mail.thread', 'mail.activity.mixin']
    _description = 'Production Bundle'
    _order = 'production_date desc, id desc'

    name = fields.Char(required=True, copy=False, index=True, default='New', tracking=True)
    barcode = fields.Char(required=True, copy=False, index=True)
    product_id = fields.Many2one('product.product', required=True, check_company=True, ondelete='restrict', domain="[('company_id', 'in', [False, company_id])]")
    production_line_id = fields.Many2one('gt.gpr.production.line', required=True, check_company=True, ondelete='restrict', domain="[('company_id', '=', company_id)]")
    production_order_id = fields.Many2one('mrp.production', check_company=True, ondelete='restrict', domain="[('company_id', '=', company_id), ('product_id', '=', product_id)]")
    source_reference = fields.Char()
    batch_reference = fields.Char()
    style_reference = fields.Char()
    production_date = fields.Date(required=True, default=fields.Date.context_today)
    quantity = fields.Integer(required=True, default=1)
    operation_ids = fields.One2many('gt.gpr.bundle.operation', 'bundle_id', copy=False)
    work_entry_ids = fields.One2many('gt.gpr.work.entry', 'bundle_id', copy=False)
    operation_count = fields.Integer(compute='_compute_progress')
    completed_operation_count = fields.Integer(compute='_compute_progress')
    remaining_operation_count = fields.Integer(compute='_compute_progress')
    total_operation_capacity = fields.Integer(compute='_compute_progress', string='Planned operation-pieces')
    total_completed_operation_pieces = fields.Integer(compute='_compute_progress')
    total_remaining_operation_pieces = fields.Integer(compute='_compute_progress')
    production_progress = fields.Float(compute='_compute_progress', string='Operation progress (%)')
    state = fields.Selection([(s, s.title()) for s in ('draft', 'open', 'closed', 'cancelled')], required=True, default='draft', readonly=True, copy=False, tracking=True, index=True)
    responsible_id = fields.Many2one('res.users', default=lambda s: s.env.user, ondelete='restrict')
    opened_by = fields.Many2one('res.users', readonly=True, copy=False, ondelete='restrict')
    opened_at = fields.Datetime(readonly=True, copy=False)
    closed_by = fields.Many2one('res.users', readonly=True, copy=False, ondelete='restrict')
    closed_at = fields.Datetime(readonly=True, copy=False)
    cancellation_reason = fields.Text(copy=False)
    reopen_reason = fields.Text(copy=False)
    notes = fields.Text()
    _name_unique = models.Constraint('UNIQUE(company_id, name)', 'Bundle reference already exists in this company, including archived bundles.')
    _barcode_unique = models.Constraint('UNIQUE(company_id, barcode)', 'Bundle barcode already exists in this company, including archived bundles.')
    _quantity_positive = models.Constraint('CHECK(quantity > 0)', 'Quantity must be positive.')

    def _audit_fields(self):
        return {'state', 'opened_by', 'opened_at', 'closed_by', 'closed_at'}

    def _summary_fields(self):
        return {'operation_count', 'completed_operation_count', 'remaining_operation_count', 'total_operation_capacity', 'total_completed_operation_pieces', 'total_remaining_operation_pieces', 'production_progress'}

    @api.depends('operation_ids', 'operation_ids.completed_quantity', 'operation_ids.planned_quantity')
    def _compute_progress(self):
        for rec in self:
            ops = rec.operation_ids
            planned = sum(ops.mapped('planned_quantity'))
            completed = sum(ops.mapped('completed_quantity'))
            rec.operation_count = len(ops)
            rec.completed_operation_count = len(ops.filtered(lambda op: op.remaining_quantity == 0))
            rec.remaining_operation_count = len(ops) - rec.completed_operation_count
            rec.total_operation_capacity = planned
            rec.total_completed_operation_pieces = completed
            rec.total_remaining_operation_pieces = planned - completed
            rec.production_progress = completed / planned * 100 if planned else 0

    def _company_links(self):
        return ('product_id', 'production_line_id', 'production_order_id')

    @api.constrains('company_id', 'product_id', 'production_line_id', 'production_order_id', 'quantity', 'name', 'barcode')
    def _validate_configuration(self):
        from .integrity import lock_references
        lock_references(self.env, [('manufacturing', i) for i in self.production_order_id.ids])
        self._check_owned_relations()
        for rec in self:
            positive_integer(rec.quantity)
            rec._clean_identifier(rec.name)
            rec._clean_identifier(rec.barcode)
            if rec.production_order_id and rec.production_order_id.product_id != rec.product_id:
                raise ValidationError(_('Manufacturing Order must match the garment product.'))
            if rec.state == 'draft' and rec.production_order_id.state == 'cancel':
                raise ValidationError(_('Cancelled Manufacturing Orders cannot be linked to new bundles.'))

    @api.model_create_multi
    def create(self, vals_list):
        require_role(self.env, ('supervisor', 'manager'))
        self.check_access('create')
        companies = [vals.get('company_id', self.env.company.id) for vals in vals_list]
        for company in companies:
            self._validate_company_access(company)
        # Lock the complete batch in company order, independent of import order.
        production_lock(self.env, companies)
        prepared = []
        for original in vals_list:
            vals = dict(original)
            if set(vals) & (self._audit_fields() | self._summary_fields() | {'work_entry_ids'}):
                raise AccessError(_('Use bundle lifecycle actions; production history is generated.'))
            vals['quantity'] = positive_integer(vals.get('quantity', 1))
            company = vals.setdefault('company_id', self.env.company.id)
            self._validate_company_access(company)
            sequence = self.env['ir.sequence'].with_company(company).next_by_code('gt.gpr.bundle')
            vals['name'] = self._clean_identifier(vals.get('name', sequence or 'GPR/' + uuid4().hex.upper()))
            vals['barcode'] = self._clean_identifier(vals.get('barcode', f'GPR-B-{company}-{uuid4().hex.upper()}'))
            vals.update({k: ('draft' if k == 'state' else False) for k in self._audit_fields()})
            prepared.append(vals)
        return super(Bundle, clean_context(self)).create(prepared)

    def write(self, vals):
        require_role(self.env, ('supervisor', 'manager'))
        self.check_access('write')
        if set(vals) & (self._audit_fields() | self._summary_fields() | {'work_entry_ids'}):
            raise AccessError(_('Use authorized lifecycle actions. Calculated production is immutable.'))
        production_lock(self.env, self.company_id.ids)
        frozen = {'name', 'barcode', 'company_id', 'product_id', 'production_line_id', 'production_order_id', 'production_date', 'quantity', 'operation_ids', 'source_reference', 'batch_reference', 'style_reference'}
        if set(vals) & frozen and any(r.state != 'draft' for r in self):
            raise UserError(_('Opened bundle identity and operation capacity are frozen.'))
        if 'cancellation_reason' in vals and any(r.state == 'cancelled' for r in self):
            raise UserError(_('The cancellation evidence is permanent.'))
        if 'quantity' in vals:
            vals = dict(vals, quantity=positive_integer(vals['quantity']))
        if 'name' in vals:
            vals = dict(vals, name=self._clean_identifier(vals['name']))
        return super().write(vals)

    def action_prepare_operations(self):
        require_role(self.env, ('supervisor', 'manager'))
        self.check_access('write')
        production_lock(self.env, self.company_id.ids)
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Only draft bundles can be prepared.'))
            mappings = self.env['gt.gpr.style.operation'].search([
                ('company_id', '=', rec.company_id.id), ('product_id', '=', rec.product_id.id),
                ('operation_id.active', '=', True), '|', ('production_line_id', '=', False), ('production_line_id', '=', rec.production_line_id.id)])
            existing = rec.operation_ids.operation_id
            for mapping in mappings:
                if mapping.operation_id not in existing:
                    self.env['gt.gpr.bundle.operation'].create({'bundle_id': rec.id, 'source_style_operation_id': mapping.id, 'planned_quantity': rec.quantity})
        return True

    def _lifecycle(self, target):
        require_role(self.env, ('manager',) if target == 'reopen' else ('supervisor', 'manager'))
        self.check_access('write')
        production_lock(self.env, self.company_id.ids)
        for rec in self.sorted('id'):
            values = {}
            if target == 'open':
                if rec.state != 'draft' or not rec.active:
                    raise UserError(_('Only active draft bundles may be opened.'))
                rec._validate_configuration()
                if not rec.product_id.active or not rec.production_line_id.active or rec.production_order_id.state == 'cancel':
                    raise ValidationError(_('Product, line and Manufacturing Order must be available.'))
                if not rec.operation_ids:
                    raise ValidationError(_('Add valid operations before opening the bundle.'))
                rec.operation_ids._validate_mapping()
                rec.operation_ids._freeze_snapshots()
                values = {'state': 'open', 'opened_by': self.env.uid, 'opened_at': fields.Datetime.now()}
            elif target == 'closed':
                if rec.state != 'open' or rec.remaining_operation_count or not rec.operation_ids:
                    raise UserError(_('All operations must be complete before closure.'))
                values = {'state': 'closed', 'closed_by': self.env.uid, 'closed_at': fields.Datetime.now()}
            elif target == 'reopen':
                if rec.state != 'closed' or not (rec.reopen_reason or '').strip():
                    raise ValidationError(_('Reopening requires a closed bundle and a documented reason.'))
                rec._check_reopen_eligible()
                values = {'state': 'open'}
            elif target == 'cancelled':
                if rec.state not in ('draft', 'open') or rec.work_entry_ids or not (rec.cancellation_reason or '').strip():
                    raise ValidationError(_('Cancellation requires an unused draft/open bundle and a reason.'))
                values = {'state': 'cancelled'}
            super(Bundle, rec).write(values)
            rec.message_post(body=_('Production lifecycle: %s. Reason: %s', target, rec.reopen_reason if target == 'reopen' else rec.cancellation_reason or ''))
        return True

    def _check_reopen_eligible(self):
        """Extend for Phase 3/4 downstream approval restrictions."""
        return True

    def action_open(self):
        return self._lifecycle('open')

    def action_close(self):
        return self._lifecycle('closed')

    def action_reopen(self):
        return self._lifecycle('reopen')

    def action_cancel(self):
        return self._lifecycle('cancelled')

    def copy(self, default=None):
        self.ensure_one()
        require_role(self.env, ('supervisor', 'manager'))
        self.check_access('read')
        if default:
            raise AccessError(_('Copy overrides are not supported. Configure the new draft after copying.'))
        if self.state == 'cancelled':
            raise UserError(_('Cancelled bundles cannot be copied.'))
        copied = self.create({k: self[k].id if self._fields[k].type == 'many2one' else self[k] for k in ('company_id', 'product_id', 'production_line_id', 'production_order_id', 'quantity', 'source_reference', 'batch_reference', 'style_reference')})
        copied.action_prepare_operations()
        return copied

    def unlink(self):
        require_role(self.env, ('supervisor', 'manager'))
        self.check_access('unlink')
        production_lock(self.env, self.company_id.ids)
        if any(r.state != 'draft' or r.opened_at or r.work_entry_ids for r in self):
            raise UserError(_('Retain historical bundles for audit.'))
        self.operation_ids.unlink()
        return models.Model.unlink(self)

    def action_view_entries(self):
        self.ensure_one()
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'name': _('Production Entries'), 'res_model': 'gt.gpr.work.entry', 'view_mode': 'list,form', 'domain': [('bundle_id', '=', self.id)]}

    def action_view_operations(self):
        self.ensure_one()
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'name': _('Applicable Operations'), 'res_model': 'gt.gpr.bundle.operation', 'view_mode': 'list,form', 'domain': [('bundle_id', '=', self.id)]}

    def action_view_manufacturing_order(self):
        self.ensure_one()
        self.check_access('read')
        self.production_order_id.check_access('read')
        return {'type': 'ir.actions.act_window', 'res_model': 'mrp.production', 'res_id': self.production_order_id.id, 'view_mode': 'form'}


class ManufacturingProduction(models.Model):
    _inherit = 'mrp.production'

    def write(self, vals):
        if set(vals) & {'company_id', 'product_id', 'state'}:
            from .integrity import lock_references
            self.check_access('write')
            lock_references(self.env, [('manufacturing', i) for i in self.ids])
            self.env['gt.gpr.bundle'].flush_model(['production_order_id', 'state'])
            # Existence-only reverse integrity check after standard source access.
            # Does not disclose garment data or grant operational users MRP writes.
            for rec in self:
                self.env.cr.execute('''SELECT EXISTS(SELECT 1 FROM gt_gpr_bundle
                    WHERE production_order_id=%s AND (company_id != %s OR product_id != %s
                        OR (%s AND state='draft')))''',
                    [rec.id, vals.get('company_id', rec.company_id.id), vals.get('product_id', rec.product_id.id), vals.get('state') == 'cancel'])
                if self.env.cr.fetchone()[0]:
                    raise ValidationError(_('The Manufacturing Order change would invalidate a garment bundle.'))
        return super().write(vals)


class BundleTicket(models.AbstractModel):
    _name = 'report.gt_garment_piece_rate_pay.bundle_ticket'
    _description = 'Authorized Production Bundle Ticket'

    def _get_report_values(self, docids, data=None):
        require_role(self.env, ('supervisor', 'manager'))
        docs = self.env['gt.gpr.bundle'].browse(docids)
        docs.check_access('read')
        return {'doc_ids': docids, 'doc_model': 'gt.gpr.bundle', 'docs': docs}
