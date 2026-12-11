from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class Worker(models.Model):
    _name = 'gt.gpr.worker'
    _inherit = 'gt.gpr.master.mixin'
    _description = 'Garment Worker Profile'
    _order = 'name, id'

    # The only stored employee projection is the public work name. The related
    # compute uses Odoo's narrow related-field elevation; no private HR fields.
    name = fields.Char(related='employee_id.name', store=True, readonly=True)
    employee_active = fields.Boolean(related='employee_id.active', readonly=True, help='Public eligibility flag from the employee master; no private HR data.')
    employee_id = fields.Many2one('hr.employee', required=True, check_company=True, ondelete='restrict', groups='gt_garment_piece_rate_pay.group_supervisor,gt_garment_piece_rate_pay.group_payroll,gt_garment_piece_rate_pay.group_manager', domain="[('company_id', '=', company_id)]")
    worker_code = fields.Char(required=True, copy=False, index=True)
    barcode = fields.Char(required=True, copy=False, index=True, help='Worker identification only. Does not grant access to earnings or authenticate a user.')
    production_line_id = fields.Many2one('gt.gpr.production.line', check_company=True, ondelete='restrict', domain="[('company_id', '=', company_id)]")
    allowed_operation_ids = fields.Many2many('gt.gpr.operation', check_company=True, domain="[('company_id', '=', company_id)]")
    piece_work_enabled = fields.Boolean(default=True)
    notes = fields.Text(groups='gt_garment_piece_rate_pay.group_supervisor,gt_garment_piece_rate_pay.group_payroll,gt_garment_piece_rate_pay.group_manager')
    _employee_unique = models.Constraint('UNIQUE(company_id, employee_id)', 'Only one worker profile is permitted per employee and company.')
    _code_unique = models.Constraint('UNIQUE(company_id, worker_code)', 'Worker code must be unique within the company.')
    _barcode_unique = models.Constraint('UNIQUE(company_id, barcode)', 'Worker barcode must be unique within the company.')

    def _company_links(self):
        return ('employee_id', 'production_line_id', 'allowed_operation_ids')

    @api.constrains('employee_id', 'company_id', 'production_line_id', 'allowed_operation_ids')
    def _check_relations(self):
        self._check_owned_relations()

    def _ensure_production_eligible(self, operation=None):
        self.ensure_one()
        self.check_access('read')
        self._validate_company_access(self.company_id.id)
        if not self.active or not self.piece_work_enabled or not self.employee_active:
            raise ValidationError(_('Worker is not eligible for new production.'))
        if operation:
            operation.check_access('read')
            if operation.company_id != self.company_id or not operation.active or operation not in self.allowed_operation_ids:
                raise ValidationError(_('Worker is not authorized for this operation.'))
        return True
