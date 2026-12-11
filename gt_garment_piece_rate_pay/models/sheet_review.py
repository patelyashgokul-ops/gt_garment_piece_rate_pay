from odoo import fields, models, _
from odoo.exceptions import AccessError, ValidationError
from .quality_common import FINANCIAL
from .financial_common import authorize, task, fingerprint, text_required, atomic


class SheetReview(models.Model):
    _name = 'gt.gpr.sheet.review'
    _inherit = ['gt.gpr.immutable.evidence', 'mail.thread', 'mail.activity.mixin']
    _description = 'Sanitized Production Review'
    _check_company_auto = True

    name = fields.Char(required=True)
    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='restrict')
    sheet_id = fields.Many2one('gt.gpr.sheet', required=True, check_company=True, ondelete='restrict', groups=FINANCIAL)
    revision_number = fields.Integer(required=True)
    review_reference = fields.Char(required=True)
    worker_count = fields.Integer()
    accepted_operation_quantity = fields.Integer()
    production_source_count = fields.Integer()
    operational_exception_count = fields.Integer()
    operational_review_lines = fields.Text(required=True)
    assigned_reviewer_id = fields.Many2one('res.users', required=True, index=True, ondelete='restrict')
    reviewed_by = fields.Many2one('res.users', ondelete='restrict')
    reviewed_at = fields.Datetime()
    review_notes = fields.Text()
    review_result = fields.Selection([('confirmed', 'Confirmed'), ('returned', 'Returned')])
    snapshot_fingerprint = fields.Char(required=True, groups=FINANCIAL)
    state = fields.Selection([(s, s.title()) for s in ('pending', 'confirmed', 'returned', 'superseded', 'cancelled')], required=True, index=True)
    _revision = models.Constraint('UNIQUE(sheet_id, revision_number)', 'This revision already has a review task.')

    @atomic
    def action_review(self, notes='', return_to_draft=False):
        authorize(self, ('supervisor', 'manager'))
        if self.assigned_reviewer_id.id != self.env.uid:
            raise AccessError(_('Only the assigned production reviewer may decide this review.'))
        if self.state == 'confirmed' and not return_to_draft:
            return True
        if self.state != 'pending':
            raise ValidationError(_('This review is no longer pending.'))
        # Narrow elevation: supervisor has no financial ACL. The private sheet
        # is used only to validate the submitted revision and update workflow.
        sheet = self.sudo().sheet_id
        if sheet.state != 'submitted' or sheet.revision_number != self.revision_number or fingerprint(sheet._snapshot()) != self.sudo().snapshot_fingerprint:
            raise ValidationError(_('Review revision is stale; ask payroll to prepare it again.'))
        sheet._validate_sources()
        if self.operational_exception_count or return_to_draft:
            notes = text_required(notes)
        self._transition(dict(state='returned' if return_to_draft else 'confirmed',
            review_result='returned' if return_to_draft else 'confirmed', review_notes=notes,
            reviewed_by=self.env.uid, reviewed_at=fields.Datetime.now()))
        if return_to_draft:
            sheet._return(notes)
        else:
            sheet._transition(dict(state='reviewed', reviewed_by=self.env.uid, reviewed_at=fields.Datetime.now()))
            managers = self.env['res.users'].sudo().search([('active', '=', True), ('share', '=', False),
                ('company_ids', 'in', self.company_id.ids)]).filtered(lambda u: u.id not in (sheet.submitted_by.id, self.env.uid)
                    and u.has_group('gt_garment_piece_rate_pay.group_manager'))
            if managers:
                task(sheet, managers[:1], _('Reviewed earnings sheet awaiting approval'))
        self.sudo().activity_ids.action_done()
        return True

    def action_open_review(self):
        self.ensure_one()
        self.check_access('read')
        return dict(type='ir.actions.act_window', res_model='gt.gpr.sheet.review.wizard', view_mode='form', target='new',
            context=dict(default_review_id=self.id, default_company_id=self.company_id.id))
