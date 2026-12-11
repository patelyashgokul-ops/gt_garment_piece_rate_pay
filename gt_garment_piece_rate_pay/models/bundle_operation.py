from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError
from .bundle import positive_integer, require_role, production_lock, clean_context


class BundleOperation(models.Model):
    _name = 'gt.gpr.bundle.operation'
    _description = 'Bundle Operation Capacity'
    _order = 'sequence, id'
    _rec_name = 'operation_name_snapshot'
    _check_company_auto = True

    bundle_id = fields.Many2one('gt.gpr.bundle', required=True, ondelete='restrict', index=True, check_company=True)
    company_id = fields.Many2one(related='bundle_id.company_id', store=True, required=True, precompute=True, index=True)
    product_id = fields.Many2one(related='bundle_id.product_id', store=True, required=True, precompute=True)
    operation_id = fields.Many2one('gt.gpr.operation', required=True, ondelete='restrict', check_company=True)
    source_style_operation_id = fields.Many2one('gt.gpr.style.operation', required=True, ondelete='restrict', check_company=True, domain="[('company_id', '=', company_id), ('product_id', '=', product_id)]")
    operation_name_snapshot = fields.Char(readonly=True)
    operation_code_snapshot = fields.Char(readonly=True)
    operation_barcode_snapshot = fields.Char(readonly=True)
    sequence = fields.Integer(default=10)
    planned_quantity = fields.Integer(required=True)
    completed_quantity = fields.Integer(compute='_compute_production')
    remaining_quantity = fields.Integer(compute='_compute_production')
    completion_percentage = fields.Float(compute='_compute_production')
    work_entry_ids = fields.One2many('gt.gpr.work.entry', 'bundle_operation_id')
    worker_count = fields.Integer(compute='_compute_production')
    last_production_date = fields.Date(compute='_compute_production')
    state = fields.Selection([(s, s.replace('_', ' ').title()) for s in ('pending', 'in_progress', 'completed')], compute='_compute_production', search='_search_state')
    _unique_operation = models.Constraint('UNIQUE(bundle_id, operation_id)', 'An operation may occur only once in a bundle.')
    _positive = models.Constraint('CHECK(planned_quantity > 0)', 'Capacity must be positive.')

    @api.depends('work_entry_ids.state', 'work_entry_ids.completed_quantity', 'work_entry_ids.worker_id', 'work_entry_ids.work_date', 'planned_quantity')
    def _compute_production(self):
        groups = self.env['gt.gpr.work.entry']._read_group(
            [('bundle_operation_id', 'in', self.ids), ('state', '=', 'recorded')],
            ['bundle_operation_id'], ['completed_quantity:sum', 'worker_id:count_distinct', 'work_date:max']) if self.ids else []
        totals = {op.id: (qty, workers, last) for op, qty, workers, last in groups}
        for rec in self:
            qty, workers, last = totals.get(rec.id, (0, 0, False))
            rec.completed_quantity = qty
            rec.remaining_quantity = rec.planned_quantity - qty
            rec.completion_percentage = qty / rec.planned_quantity * 100 if rec.planned_quantity else 0
            rec.worker_count = workers
            rec.last_production_date = last
            rec.state = 'completed' if rec.remaining_quantity == 0 else ('in_progress' if qty else 'pending')

    def _search_state(self, operator, value):
        # State is authoritative, intentionally not a client-writable stored total.
        if operator not in ('=', 'in'):
            return NotImplemented
        values = [value] if operator == '=' else value
        return [('id', 'in', self.search([]).filtered(lambda op: op.state in values).ids)]

    def _validate_mapping(self):
        for rec in self:
            mapping = rec.source_style_operation_id
            mapping.check_access('read')
            if (not mapping.active or not mapping.operation_id.active or mapping.company_id != rec.company_id
                    or mapping.product_id != rec.product_id or mapping.operation_id != rec.operation_id
                    or (mapping.production_line_id and mapping.production_line_id != rec.bundle_id.production_line_id)):
                raise ValidationError(_('Use an active style operation applicable to this product, company and production line.'))
            positive_integer(rec.planned_quantity)
            if rec.planned_quantity > rec.bundle_id.quantity:
                raise ValidationError(_('Operation capacity cannot exceed the bundle garment quantity.'))

    def _freeze_snapshots(self):
        for rec in self:
            super(BundleOperation, rec).write({'operation_name_snapshot': rec.operation_id.name, 'operation_code_snapshot': rec.operation_id.code, 'operation_barcode_snapshot': rec.operation_id.barcode})

    @api.model_create_multi
    def create(self, vals_list):
        require_role(self.env, ('supervisor', 'manager'))
        self.check_access('create')
        # Validate source access before acquiring all company guards together.
        # Re-read draft eligibility below after the guard invalidates ORM caches.
        bundles = self.env['gt.gpr.bundle'].browse()
        for original in vals_list:
            bundle = self.env['gt.gpr.bundle'].browse(original.get('bundle_id')).exists()
            bundle.ensure_one()
            bundle.check_access('write')
            bundles |= bundle
        production_lock(self.env, bundles.company_id.ids)
        prepared = []
        for original in vals_list:
            if set(original) - {'bundle_id', 'source_style_operation_id', 'planned_quantity', 'sequence'}:
                raise AccessError(_('Operation identity and totals are derived from the mapping.'))
            vals = dict(original)
            bundle = self.env['gt.gpr.bundle'].browse(vals.get('bundle_id')).exists()
            bundle.ensure_one()
            bundle.check_access('write')
            if bundle.state != 'draft':
                raise UserError(_('Operations can only be configured in draft.'))
            mapping = self.env['gt.gpr.style.operation'].browse(vals.get('source_style_operation_id')).exists()
            mapping.ensure_one()
            mapping.check_access('read')
            vals.update(operation_id=mapping.operation_id.id, sequence=vals.get('sequence', mapping.sequence), planned_quantity=positive_integer(vals.get('planned_quantity', bundle.quantity)), operation_name_snapshot=mapping.operation_id.name, operation_code_snapshot=mapping.operation_id.code, operation_barcode_snapshot=mapping.operation_id.barcode)
            prepared.append(vals)
        result = super(BundleOperation, clean_context(self)).create(prepared)
        result._validate_mapping()
        return result

    def write(self, vals):
        require_role(self.env, ('supervisor', 'manager'))
        self.check_access('write')
        production_lock(self.env, self.company_id.ids)
        if any(r.bundle_id.state != 'draft' for r in self):
            raise UserError(_('Opened operation configuration is frozen.'))
        if set(vals) - {'planned_quantity', 'sequence'}:
            raise AccessError(_('Replace a draft operation row to change its mapping.'))
        if 'planned_quantity' in vals:
            vals = dict(vals, planned_quantity=positive_integer(vals['planned_quantity']))
            if any(vals['planned_quantity'] > rec.bundle_id.quantity for rec in self):
                raise ValidationError(_('Operation capacity cannot exceed the bundle garment quantity.'))
        return super().write(vals)

    def unlink(self):
        require_role(self.env, ('supervisor', 'manager'))
        self.check_access('unlink')
        production_lock(self.env, self.company_id.ids)
        if any(r.bundle_id.state != 'draft' or r.work_entry_ids for r in self):
            raise UserError(_('Historical operations cannot be deleted.'))
        return super().unlink()
