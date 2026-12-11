from odoo import fields, models


class SheetReviewWizard(models.TransientModel):
    _name = 'gt.gpr.sheet.review.wizard'
    _description = 'Confirm or Return Production Review'
    _check_company_auto = True
    review_id = fields.Many2one('gt.gpr.sheet.review', required=True, check_company=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company)
    review_notes = fields.Text()
    return_to_draft = fields.Boolean()

    def action_review(self):
        self.ensure_one()
        self.check_access('read')
        self.review_id.action_review(self.review_notes or '', self.return_to_draft)
        return {'type': 'ir.actions.act_window_close'}


class SheetApproveWizard(models.TransientModel):
    _name = 'gt.gpr.sheet.approve.wizard'
    _description = 'Manager Earnings Approval and Partial Approval Justification'
    _check_company_auto = True
    sheet_id = fields.Many2one('gt.gpr.sheet', required=True, check_company=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company)
    partial_reason = fields.Text(help='Required when unresolved excluded items remain. Approval does not waive remaining compensation.')

    def action_approve(self):
        self.ensure_one()
        self.check_access('read')
        self.sheet_id.action_approve(self.partial_reason or '')
        return {'type': 'ir.actions.act_window_close'}
