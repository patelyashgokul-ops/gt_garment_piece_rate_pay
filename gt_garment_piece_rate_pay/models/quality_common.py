"""Phase 3 workflow primitives. Company revision guard is always acquired first.

The guard is shared with production, voiding and agreement changes. Its UPDATE
causes stale repeatable-read transactions to fail and reach Odoo's retry boundary.
Never catch database/serialization errors in business workflows.
"""
from decimal import Decimal, InvalidOperation
from uuid import uuid4
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from .bundle import clean_context, positive_integer, production_lock, production_today, require_role

FINANCIAL = 'gt_garment_piece_rate_pay.group_payroll,gt_garment_piece_rate_pay.group_manager'


def quantity(value, positive=False):
    if positive:
        return positive_integer(value)
    try:
        number = Decimal(str(value))
        if isinstance(value, bool) or not number.is_finite() or number < 0 or number != number.to_integral_value() or number > 2147483647:
            raise ValueError()
        return int(number)
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError(_('Quantity must be a nonnegative whole number.')) from None


def source_entry(env, entry_id):
    entry = env['gt.gpr.work.entry'].browse(entry_id).exists()
    entry.ensure_one()
    entry.check_access('read')
    if entry.company_id.id not in env.companies.ids:
        raise AccessError(_('Select the source company.'))
    production_lock(env, entry.company_id.ids)
    if entry.state != 'recorded':
        raise ValidationError(_('Void production cannot receive quality or financial events.'))
    return entry


def source_values(entry):
    return dict(
        {key: entry[key].id for key in ('company_id', 'bundle_id', 'bundle_operation_id', 'worker_id',
                                      'product_id', 'operation_id', 'production_line_id')},
        work_entry_id=entry.id, work_date=entry.work_date)


def business_date(record, value, earliest):
    try:
        day = fields.Date.to_date(value) if value else production_today(record)
    except (ValueError, TypeError):
        raise ValidationError(_('Invalid business date.')) from None
    today = production_today(record)
    if not day or day < earliest or day > today:
        raise ValidationError(_('Date must be between original work date and today.'))
    if day < today:
        require_role(record.env, ('manager',))
    return day


def reference(record):
    return record.env['ir.sequence'].with_company(record.company_id).next_by_code(record._name) or record._name.upper() + '/' + uuid4().hex


class ImmutableEvidence(models.AbstractModel):
    _name = 'gt.gpr.immutable.evidence'
    _description = 'Protected Generated Evidence'

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError(_('Use the authorized workflow to generate evidence.'))

    def write(self, vals):
        raise AccessError(_('Historical evidence is immutable.'))

    def unlink(self):
        raise AccessError(_('Historical evidence must be retained.'))

    def copy(self, default=None):
        raise AccessError(_('Historical evidence cannot be copied.'))

    @api.model
    def _generate(self, values):
        # Private method: only server-constructed payloads, never an RPC bypass flag.
        return super(ImmutableEvidence, clean_context(self).sudo()).create(values)

    def _transition(self, values):
        return super(ImmutableEvidence, self.sudo()).write(values)
