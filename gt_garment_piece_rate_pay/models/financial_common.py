"""Financial workflow helpers; company guard precedes every state mutation.

Private evidence creation/transition methods accept server-built values only.
Public callers must check their role and record access before using them.
"""
import hashlib
import json
from functools import wraps
from decimal import Decimal
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from .bundle import require_role, production_lock, clean_context
from .quality_common import FINANCIAL


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, default=str)


def fingerprint(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def amount(value):
    return format(Decimal(str(value or 0)).normalize(), 'f')


def check_monetary_grouping(record, domain, groupby, aggregates):
    monetary = any(spec.split(':')[0] in record._fields and record._fields[spec.split(':')[0]].type == 'monetary'
        and spec.split(':')[-1] not in ('count','count_distinct') for spec in aggregates)
    if monetary and not {'company_id','currency_id'}.intersection(groupby):
        if len(record._read_group(domain, ['currency_id'], ['__count'])) > 1:
            raise ValidationError(_('Group financial totals by company or currency.'))


def text_required(value):
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(_('A documented reason is required.'))
    return value.strip()


def atomic(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self.env.cr.savepoint():
            return method(self, *args, **kwargs)
    return wrapped


def authorize(record, roles=('payroll', 'manager')):
    record.ensure_one()
    require_role(record.env, roles)
    record.check_access('read')
    production_lock(record.env, record.company_id.ids)


def assignee(env, user_id, company, roles):
    user = env['res.users'].browse(user_id).exists()
    user.ensure_one()
    user.check_access('read')
    if not user.active or user.share or company not in user.company_ids or not any(
            user.has_group('gt_garment_piece_rate_pay.group_' + role) for role in roles):
        raise ValidationError(_('Choose an authorized internal user in this company.'))
    return user


def validate_inputs(env, values, company, links):
    """Check all caller-supplied source IDs before narrow generated-record sudo."""
    for key, model in links.items():
        if not values.get(key):
            continue
        source = env[model].with_context(active_test=False).browse(values[key]).exists()
        source.ensure_one()
        source.check_access('read')
        if source.company_id != company:
            raise ValidationError(_('All source references must belong to the selected company.'))


def task(record, user, summary):
    # The destination is either a financial record assigned to a financial user,
    # or a sanitized review assigned to a supervisor. No amounts enter mail.
    if not record.sudo().activity_ids.filtered(lambda a: a.user_id.id == user.id and a.summary == summary):
        record.sudo().activity_schedule('mail.mail_activity_data_todo', user_id=user.id, summary=summary)


class FinancialEvidence(models.AbstractModel):
    _name = 'gt.gpr.financial.evidence'
    _inherit = ['gt.gpr.immutable.evidence', 'mail.thread', 'mail.activity.mixin']
    _description = 'Confidential Financial Workflow Evidence'

    @api.model
    def _generate(self, values):
        protected = self.with_context(mail_create_nosubscribe=True, mail_create_nolog=True, tracking_disable=True)
        return super(FinancialEvidence, protected)._generate(values)

    def message_subscribe(self, partner_ids=None, subtype_ids=None):
        self.check_access('read')
        for rec in self:
            users = self.env['res.users'].sudo().search([('partner_id', 'in', partner_ids or []),
                ('company_ids', 'in', rec.company_id.ids), ('active', '=', True), ('share', '=', False)])
            permitted = users.filtered(lambda u: any(u.has_group('gt_garment_piece_rate_pay.group_' + r)
                                                    for r in ('payroll', 'manager')))
            if set(partner_ids or []) - set(permitted.partner_id.ids):
                raise AccessError(_('Financial communication requires authorized financial recipients.'))
        return super().message_subscribe(partner_ids, subtype_ids)

    def message_post(self, **kwargs):
        self.check_access('read')
        if kwargs.get('partner_ids'):
            self.message_subscribe(kwargs['partner_ids'])
        # Internal notes only; followers are constrained above.
        kwargs['subtype_xmlid'] = 'mail.mt_note'
        return super().message_post(**kwargs)

    def message_notify(self, **kwargs):
        self.check_access('read')
        if kwargs.get('partner_ids'):
            self.message_subscribe(kwargs['partner_ids'])
        return super().message_notify(**kwargs)

    @api.model
    def _read_group(self, domain, groupby=(), aggregates=(), having=(), offset=0, limit=None, order=None):
        monetary = any(spec.split(':')[0] in self._fields and self._fields[spec.split(':')[0]].type == 'monetary'
            and spec.split(':')[-1] not in ('count', 'count_distinct') for spec in aggregates)
        if monetary and not {'company_id', 'currency_id'}.intersection(groupby):
            currencies = super()._read_group(domain, groupby=['currency_id'], aggregates=['__count'])
            if len(currencies) > 1:
                raise ValidationError(_('Group financial totals by company or currency.'))
        return super()._read_group(domain, groupby, aggregates, having, offset, limit, order)

