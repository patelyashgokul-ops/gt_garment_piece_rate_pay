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
