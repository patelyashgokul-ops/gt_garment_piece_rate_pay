from uuid import uuid4
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from .bundle import clean_context, require_role, production_lock, production_today
from .quality_common import quantity, source_entry, source_values, business_date


class RejectionReason(models.Model):
    _name = 'gt.gpr.rejection.reason'
    _inherit = 'gt.gpr.master.mixin'
    _description = 'Company Rejection Reason'

    name = fields.Char(required=True)
    code = fields.Char(required=True)
    description = fields.Text()
    _code_unique = models.Constraint('UNIQUE(company_id, code)', 'Reason code must be unique within the company.')

    @api.model_create_multi
    def create(self, vals_list):
        require_role(self.env, ('manager',))
        return super().create(vals_list)

    def write(self, vals):
        require_role(self.env, ('manager',))
        return super().write(vals)


class QualityReview(models.Model):
    _name = 'gt.gpr.quality.review'
    _inherit = ['gt.gpr.immutable.evidence', 'mail.thread']
    _description = 'Production Quality Decision'
    _check_company_auto = True
    _order = 'id'

    name = fields.Char(required=True, readonly=True)
    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='restrict')
    work_entry_id = fields.Many2one('gt.gpr.work.entry', required=True, index=True, check_company=True, ondelete='restrict', domain="[('company_id', '=', company_id), ('state', '=', 'recorded')]")
    bundle_id = fields.Many2one('gt.gpr.bundle', required=True, check_company=True, ondelete='restrict')
    bundle_operation_id = fields.Many2one('gt.gpr.bundle.operation', required=True, check_company=True, ondelete='restrict')
    worker_id = fields.Many2one('gt.gpr.worker', required=True, check_company=True, index=True, ondelete='restrict')
    product_id = fields.Many2one('product.product', required=True, check_company=True, ondelete='restrict')
    operation_id = fields.Many2one('gt.gpr.operation', required=True, check_company=True, ondelete='restrict')
    production_line_id = fields.Many2one('gt.gpr.production.line', required=True, check_company=True, ondelete='restrict')
    work_date = fields.Date(required=True)
    inspection_date = fields.Date(required=True)
    inspected_quantity = fields.Integer(required=True)
    accepted_quantity = fields.Integer(required=True)
    rejected_quantity = fields.Integer(required=True)
    rejection_reason_id = fields.Many2one('gt.gpr.rejection.reason', check_company=True, ondelete='restrict', domain="[('company_id', '=', company_id)]")
    inspection_notes = fields.Text()
    evidence_attachment_ids = fields.One2many('ir.attachment', 'res_id', domain=[('res_model', '=', 'gt.gpr.quality.review')], readonly=True)
    reviewed_by = fields.Many2one('res.users', required=True, ondelete='restrict')
    reviewed_at = fields.Datetime(required=True)
    confirmed_by = fields.Many2one('res.users', ondelete='restrict')
    confirmed_at = fields.Datetime(index=True)
    acceptance_date = fields.Date(readonly=True, help='Business date captured at confirmation; independent of later inspector timezone changes.')
    request_token = fields.Char(required=True, index=True)
    state = fields.Selection([(s, s.title()) for s in ('draft', 'confirmed', 'cancelled')], required=True, readonly=True)
    _token_unique = models.Constraint('UNIQUE(company_id, request_token)', 'Quality request token already exists.')
    _quantities = models.Constraint('CHECK(inspected_quantity > 0 AND accepted_quantity >= 0 AND rejected_quantity >= 0 AND accepted_quantity + rejected_quantity = inspected_quantity)', 'Inspection quantities do not reconcile.')
    _reason_required = models.Constraint('CHECK(rejected_quantity = 0 OR rejection_reason_id IS NOT NULL)', 'Rejection requires a reason.')
    _confirmation = models.Constraint("CHECK(state != 'confirmed' OR (confirmed_at IS NOT NULL AND confirmed_by IS NOT NULL))", 'Confirmation requires audit evidence.')

    @api.model_create_multi
    def create(self, vals_list):
        require_role(self.env, ('quality', 'manager'))
        self.check_access('create')
        sources = self.env['gt.gpr.work.entry'].browse([v.get('work_entry_id') for v in vals_list]).exists()
        sources.check_access('read')
        production_lock(self.env, sources.company_id.ids)
        prepared = []
        allowed = {'work_entry_id', 'inspection_date', 'inspected_quantity', 'accepted_quantity', 'rejected_quantity', 'rejection_reason_id', 'inspection_notes', 'request_token'}
        for values in vals_list:
            if set(values) - allowed:
                raise AccessError(_('Source relationships and audit fields are generated server-side.'))
            entry = source_entry(self.env, values.get('work_entry_id'))
            vals = dict(values)
            for key in ('inspected_quantity', 'accepted_quantity', 'rejected_quantity'):
                vals[key] = quantity(vals.get(key, 0), positive=key == 'inspected_quantity')
            if vals['accepted_quantity'] + vals['rejected_quantity'] != vals['inspected_quantity']:
                raise ValidationError(_('Accepted and rejected must equal inspected quantity.'))
            if vals['inspected_quantity'] > entry.pending_quality_quantity:
                raise ValidationError(_('Inspection exceeds pending production quantity.'))
            reason = self.env['gt.gpr.rejection.reason'].browse(vals.get('rejection_reason_id')).exists()
            if vals['rejected_quantity'] and not reason:
                raise ValidationError(_('Select a rejection reason.'))
            if reason:
                reason.check_access('read')
                if reason.company_id != entry.company_id or not reason.active:
                    raise ValidationError(_('Select an active reason in the source company.'))
            token = vals.get('request_token') or uuid4().hex
            if not isinstance(token, str) or not token.strip() or len(token) > 128:
                raise ValidationError(_('A nonempty opaque request token is required.'))
            vals.update(source_values(entry), inspection_date=business_date(self, vals.get('inspection_date'), entry.work_date),
                        request_token=token.strip(), name=self.env['ir.sequence'].with_company(entry.company_id).next_by_code(self._name) or 'GPR-Q/' + uuid4().hex,
                        reviewed_by=self.env.uid, reviewed_at=fields.Datetime.now(), state='draft')
            prepared.append(vals)
        return self._generate(prepared).with_env(self.env)

    @api.model
    def submit_review(self, work_entry_id, inspected_quantity, accepted_quantity, rejected_quantity,
                      request_token, rejection_reason_id=False, inspection_date=None, inspection_notes=''):
        require_role(self.env, ('quality', 'manager'))
        entry = source_entry(self.env, work_entry_id)
        if not isinstance(request_token, str) or not request_token.strip() or len(request_token) > 128:
            raise ValidationError(_('A nonempty opaque request token is required.'))
        day = fields.Date.to_date(inspection_date) if inspection_date else production_today(self)
        payload = dict(work_entry_id=entry.id, inspected_quantity=quantity(inspected_quantity, True),
                       accepted_quantity=quantity(accepted_quantity), rejected_quantity=quantity(rejected_quantity),
                       request_token=request_token.strip(), rejection_reason_id=rejection_reason_id or False,
                       inspection_date=day, inspection_notes=inspection_notes or '')
        previous = self.search([('company_id', '=', entry.company_id.id), ('request_token', '=', request_token.strip())], limit=1)
        if previous:
            previous.check_access('read')
            if previous.reviewed_by != self.env.user:
                raise AccessError(_('This request token is unavailable.'))
            for key, value in payload.items():
                actual = previous[key].id if previous._fields[key].type == 'many2one' else previous[key]
                if (actual or False) != (value or False):
                    raise ValidationError(_('Request token conflict: inspection data differs.'))
            previous.action_confirm()
            return previous
        review = self.create(payload)
        review.action_confirm()
        return review

    def action_confirm(self):
        self.ensure_one()
        require_role(self.env, ('quality', 'manager'))
        self.check_access('read')
        entry = source_entry(self.env, self.work_entry_id.id)
        if self.state == 'confirmed':
            return True
        if self.state != 'draft' or self.inspected_quantity > entry.pending_quality_quantity:
            raise ValidationError(_('This decision is no longer eligible for confirmation.'))
        business_date(self, self.inspection_date, entry.work_date)
        with self.env.cr.savepoint():
            now = fields.Datetime.now()
            acceptance_day = fields.Date.context_today(self.with_context(tz=self.env.user.tz or 'UTC'), timestamp=now)
            self._transition(dict(state='confirmed', confirmed_by=self.env.uid, confirmed_at=now, acceptance_date=acceptance_day))
            entry.invalidate_recordset()
            entry._credit_acceptances()
        return True

    def action_cancel(self):
        require_role(self.env, ('quality', 'manager'))
        self.check_access('read')
        production_lock(self.env, self.company_id.ids)
        if any(r.state != 'draft' for r in self):
            raise ValidationError(_('Only draft inspections may be cancelled.'))
        return self._transition({'state': 'cancelled'})

    def action_report_dispute(self, notes):
        self.ensure_one()
        require_role(self.env, ('quality', 'manager'))
        self.check_access('read')
        source_entry(self.env, self.work_entry_id.id)
        if self.state != 'confirmed' or not isinstance(notes, str) or not notes.strip():
            raise ValidationError(_('A dispute requires a confirmed decision and documented evidence.'))
        result = self.env['gt.gpr.exception']._raise_condition(self.work_entry_id, 'quality_decision_dispute', notes.strip(), review=self)
        return result.with_env(self.env)

    def action_dispute_wizard(self):
        self.ensure_one()
        require_role(self.env, ('quality', 'manager'))
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'res_model': 'gt.gpr.exception.resolution.wizard', 'view_mode': 'form', 'target': 'new',
                'context': {'default_quality_review_id': self.id, 'default_company_id': self.company_id.id}}
