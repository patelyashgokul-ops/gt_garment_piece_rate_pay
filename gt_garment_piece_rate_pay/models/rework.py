from uuid import uuid4
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from .bundle import require_role, production_today, production_lock
from .quality_common import quantity, source_entry, source_values, business_date


class Rework(models.Model):
    _name = 'gt.gpr.rework'
    _inherit = ['gt.gpr.immutable.evidence', 'mail.thread']
    _description = 'Rejected Piece Recovery Attempt'
    _check_company_auto = True
    _order = 'id'

    name = fields.Char(required=True)
    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='restrict')
    work_entry_id = fields.Many2one('gt.gpr.work.entry', required=True, index=True, check_company=True, ondelete='restrict')
    source_quality_review_id = fields.Many2one('gt.gpr.quality.review', required=True, index=True, check_company=True, ondelete='restrict', domain="[('company_id', '=', company_id), ('work_entry_id', '=', work_entry_id), ('state', '=', 'confirmed'), ('rejected_quantity', '>', 0)]")
    bundle_id = fields.Many2one('gt.gpr.bundle', required=True, check_company=True, ondelete='restrict')
    bundle_operation_id = fields.Many2one('gt.gpr.bundle.operation', required=True, check_company=True, ondelete='restrict')
    original_worker_id = fields.Many2one('gt.gpr.worker', required=True, check_company=True, ondelete='restrict')
    rework_worker_id = fields.Many2one('gt.gpr.worker', required=True, check_company=True, ondelete='restrict', domain="[('company_id', '=', company_id)]")
    product_id = fields.Many2one('product.product', required=True, check_company=True, ondelete='restrict')
    operation_id = fields.Many2one('gt.gpr.operation', required=True, check_company=True, ondelete='restrict')
    production_line_id = fields.Many2one('gt.gpr.production.line', required=True, check_company=True, ondelete='restrict')
    requested_quantity = fields.Integer(required=True)
    completed_quantity = fields.Integer(default=0)
    accepted_quantity = fields.Integer(default=0)
    rejected_quantity = fields.Integer(default=0)
    remaining_rework_quantity = fields.Integer(compute='_compute_remaining')
    requested_at = fields.Datetime(required=True)
    requested_by = fields.Many2one('res.users', required=True, ondelete='restrict')
    rework_work_date = fields.Date()
    work_date = fields.Date(required=True)
    completed_at = fields.Datetime()
    completed_by = fields.Many2one('res.users', ondelete='restrict')
    inspected_at = fields.Datetime(index=True)
    acceptance_date = fields.Date(readonly=True, help='Business date captured when this recovery inspection is confirmed.')
    inspected_by = fields.Many2one('res.users', ondelete='restrict')
    reason_id = fields.Many2one('gt.gpr.rejection.reason', required=True, check_company=True, ondelete='restrict')
    notes = fields.Text()
    compensation_review_required = fields.Boolean(required=True)
    cancellation_reason = fields.Text()
    evidence_attachment_ids = fields.One2many('ir.attachment', 'res_id', domain=[('res_model', '=', 'gt.gpr.rework')], readonly=True)
    state = fields.Selection([(s, s.title()) for s in ('draft', 'assigned', 'completed', 'inspected', 'cancelled')], required=True, readonly=True)
    _quantity = models.Constraint('CHECK(requested_quantity > 0 AND completed_quantity >= 0 AND completed_quantity <= requested_quantity AND accepted_quantity >= 0 AND rejected_quantity >= 0)', 'Invalid rework quantity.')
    _inspection = models.Constraint("CHECK(state != 'inspected' OR (accepted_quantity + rejected_quantity = requested_quantity AND completed_quantity = requested_quantity AND inspected_at IS NOT NULL AND inspected_by IS NOT NULL))", 'Inspection must reconcile the entire rework attempt.')

    @api.depends('state', 'requested_quantity', 'completed_quantity', 'rejected_quantity')
    def _compute_remaining(self):
        for rec in self:
            rec.remaining_rework_quantity = rec.rejected_quantity if rec.state == 'inspected' else (0 if rec.state == 'cancelled' else rec.requested_quantity)

    @api.model_create_multi
    def create(self, vals_list):
        require_role(self.env, ('supervisor', 'manager'))
        self.check_access('create')
        sources = self.env['gt.gpr.quality.review'].browse([v.get('source_quality_review_id') for v in vals_list]).exists()
        sources.check_access('read')
        production_lock(self.env, sources.company_id.ids)
        records = self.browse()
        for values in vals_list:
            if set(values) - {'source_quality_review_id', 'rework_worker_id', 'requested_quantity', 'notes'}:
                raise AccessError(_('Use generated source relationships and workflow actions.'))
            review = self.env['gt.gpr.quality.review'].browse(values.get('source_quality_review_id')).exists()
            review.ensure_one()
            review.check_access('read')
            entry = source_entry(self.env, review.work_entry_id.id)
            if review.state != 'confirmed' or review.rejected_quantity <= 0:
                raise ValidationError(_('Rework requires a confirmed rejection lineage.'))
            worker = self.env['gt.gpr.worker'].browse(values.get('rework_worker_id')).exists()
            worker.ensure_one()
            worker.check_access('read')
            if worker.company_id != entry.company_id:
                raise ValidationError(_('Rework worker must belong to the source company.'))
            worker._ensure_production_eligible(entry.operation_id)
            qty = quantity(values.get('requested_quantity'), True)
            attempts = self.search([('source_quality_review_id', '=', review.id)])
            recovered = sum(attempts.filtered(lambda r: r.state == 'inspected').mapped('accepted_quantity'))
            reserved = sum(attempts.filtered(lambda r: r.state in ('assigned', 'completed')).mapped('requested_quantity'))
            if qty > review.rejected_quantity - recovered - reserved:
                raise ValidationError(_('Rework exceeds the unassigned rejected pieces in this lineage.'))
            different = worker != entry.worker_id
            notes = (values.get('notes') or '').strip()
            if different and not notes:
                raise ValidationError(_('Explain the assignment to a different worker.'))
            vals = source_values(entry)
            vals['original_worker_id'] = vals.pop('worker_id')
            vals.update(source_quality_review_id=review.id, rework_worker_id=worker.id, requested_quantity=qty,
                        reason_id=review.rejection_reason_id.id, notes=notes, compensation_review_required=different,
                        state='assigned', requested_at=fields.Datetime.now(), requested_by=self.env.uid,
                        name=self.env['ir.sequence'].with_company(entry.company_id).next_by_code(self._name) or 'GPR-R/' + uuid4().hex)
            rec = self._generate(vals).with_env(self.env)
            if different:
                self.env['gt.gpr.exception']._raise_condition(entry, 'cross_worker_rework_compensation',
                    _('A different worker is assigned to rework. Additional compensation remains subject to authorized review; standard operation credit belongs to the original worker.'), rework=rec)
            records |= rec
        return records

    def action_complete(self, work_date=None):
        self.ensure_one()
        require_role(self.env, ('supervisor', 'manager'))
        self.check_access('read')
        entry = source_entry(self.env, self.work_entry_id.id)
        if self.state != 'assigned':
            raise ValidationError(_('Only assigned rework can be completed.'))
        day = business_date(self, work_date, entry.work_date)
        return self._transition(dict(state='completed', completed_quantity=self.requested_quantity,
                completed_at=fields.Datetime.now(), completed_by=self.env.uid, rework_work_date=day))

    def action_inspect(self, accepted_quantity, rejected_quantity):
        self.ensure_one()
        require_role(self.env, ('quality', 'manager'))
        self.check_access('read')
        entry = source_entry(self.env, self.work_entry_id.id)
        accepted, rejected = quantity(accepted_quantity), quantity(rejected_quantity)
        if self.state == 'inspected':
            if (accepted, rejected) != (self.accepted_quantity, self.rejected_quantity):
                raise ValidationError(_('Inspection retry conflicts with confirmed evidence.'))
            return True
        if self.state != 'completed' or accepted + rejected != self.completed_quantity:
            raise ValidationError(_('Inspect the complete quantity of a completed rework attempt.'))
        with self.env.cr.savepoint():
            now = fields.Datetime.now()
            acceptance_day = fields.Date.context_today(self.with_context(tz=self.env.user.tz or 'UTC'), timestamp=now)
            self._transition(dict(state='inspected', accepted_quantity=accepted, rejected_quantity=rejected,
                            inspected_at=now, inspected_by=self.env.uid, acceptance_date=acceptance_day))
            entry.invalidate_recordset()
            entry._credit_acceptances()
        return True

    def action_cancel(self, reason):
        self.ensure_one()
        require_role(self.env, ('supervisor', 'manager'))
        self.check_access('read')
        source_entry(self.env, self.work_entry_id.id)
        if self.state not in ('draft', 'assigned') or not isinstance(reason, str) or not reason.strip():
            raise ValidationError(_('Cancel only an unused assignment with a documented reason.'))
        return self._transition(dict(state='cancelled', cancellation_reason=reason.strip()))
