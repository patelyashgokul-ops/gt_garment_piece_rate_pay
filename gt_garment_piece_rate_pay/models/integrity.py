"""Reverse company checks for standard records referenced by garment masters.

The SQL reads below return existence flags only, after normal source-record
write access checks. HR/product administrators need not receive confidential
rate ACLs merely to preserve references. No names or financial values are read.
Reference guard updates serialize forward/reverse edits under repeatable read.
"""
from odoo import models, _
from odoo.exceptions import ValidationError


def lock_references(env, keys):
    for namespace, record_id in sorted(set(keys)):
        env.cr.execute('''INSERT INTO gt_gpr_reference_guard(namespace, record_id, revision)
            VALUES (%s, %s, 1) ON CONFLICT (namespace, record_id)
            DO UPDATE SET revision = gt_gpr_reference_guard.revision + 1''', [namespace, record_id])


def check_product_company(env, variant_ids, company_id):
    if not company_id or not variant_ids:
        return  # Standard shared products remain valid for every company.
    env['gt.gpr.style.operation'].flush_model(['product_id', 'company_id'])
    env['gt.gpr.rate'].flush_model(['product_id', 'company_id'])
    env['gt.gpr.bundle'].flush_model(['product_id', 'company_id'])
    env.cr.execute('''SELECT EXISTS (
        SELECT 1 FROM gt_gpr_style_operation WHERE product_id = ANY(%s) AND company_id != %s
        UNION ALL
        SELECT 1 FROM gt_gpr_rate WHERE product_id = ANY(%s) AND company_id != %s
        UNION ALL
        SELECT 1 FROM gt_gpr_bundle WHERE product_id = ANY(%s) AND company_id != %s)''',
        [variant_ids, company_id, variant_ids, company_id, variant_ids, company_id])
    if env.cr.fetchone()[0]:
        raise ValidationError(env._('The product company change would invalidate existing garment mappings or agreements.'))


class Company(models.Model):
    _inherit = 'res.company'

    def write(self, vals):
        if 'currency_id' in vals:
            self.check_access('write')
            changed = self.filtered(lambda r: r.currency_id.id != vals['currency_id'])
            if changed:
                lock_references(self.env, [('currency', i) for i in changed.ids])
                self.env['gt.gpr.rate'].flush_model(['company_id', 'state'])
                self.env.cr.execute('''SELECT EXISTS (SELECT 1 FROM gt_gpr_rate
                    WHERE company_id = ANY(%s) AND state IN ('approved', 'retired'))''', [changed.ids])
                if self.env.cr.fetchone()[0]:
                    raise ValidationError(_('Company currency cannot change after historical garment rates have been approved.'))
        return super().write(vals)


class Employee(models.Model):
    _inherit = 'hr.employee'

    def write(self, vals):
        if 'company_id' in vals:
            self.check_access('write')
            changed = self.filtered(lambda r: r.company_id.id != vals['company_id'])
            if changed:
                lock_references(self.env, [('employee', i) for i in changed.ids])
                self.env['gt.gpr.worker'].flush_model(['employee_id', 'company_id'])
                self.env['gt.gpr.production.line'].flush_model(['supervisor_id', 'company_id'])
                self.env.cr.execute('''SELECT EXISTS (
                    SELECT 1 FROM gt_gpr_worker WHERE employee_id = ANY(%s) AND company_id IS DISTINCT FROM %s
                    UNION ALL
                    SELECT 1 FROM gt_gpr_production_line WHERE supervisor_id = ANY(%s) AND company_id IS DISTINCT FROM %s)''',
                    [changed.ids, vals['company_id'] or None, changed.ids, vals['company_id'] or None])
                if self.env.cr.fetchone()[0]:
                    raise ValidationError(_('The employee company change would invalidate existing garment worker or supervisor references.'))
        return super().write(vals)


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    def write(self, vals):
        if 'company_id' in vals:
            self.check_access('write')
            changed = self.filtered(lambda r: r.company_id.id != vals['company_id'])
            if changed:
                lock_references(self.env, [('product', i) for i in changed.ids])
                variants = self.env['product.product'].with_context(active_test=False).search([('product_tmpl_id', 'in', changed.ids)])
                check_product_company(self.env, variants.ids, vals['company_id'])
        return super().write(vals)


class ProductVariant(models.Model):
    _inherit = 'product.product'

    def write(self, vals):
        if 'product_tmpl_id' in vals:
            self.check_access('write')
            changed = self.filtered(lambda r: r.product_tmpl_id.id != vals['product_tmpl_id'])
            if changed:
                target = self.env['product.template'].browse(vals['product_tmpl_id'])
                target.check_access('read')
                lock_references(self.env, [('variant', i) for i in changed.ids]
                    + [('product', i) for i in changed.product_tmpl_id.ids + target.ids])
                check_product_company(self.env, changed.ids, target.company_id.id)
        return super().write(vals)


class Resource(models.Model):
    _inherit = 'resource.resource'

    def write(self, vals):
        if 'company_id' in vals:
            self.check_access('write')
            changed = self.filtered(lambda r: r.company_id.id != vals['company_id'])
            if changed:
                lock_references(self.env, [('resource', i) for i in changed.ids])
                self.env['gt.gpr.production.line'].flush_model(['workcenter_id', 'company_id'])
                self.env['mrp.workcenter'].flush_model(['resource_id'])
                if vals['company_id']:
                    self.env.cr.execute('''SELECT EXISTS (SELECT 1 FROM gt_gpr_production_line line
                        JOIN mrp_workcenter wc ON wc.id = line.workcenter_id
                        WHERE wc.resource_id = ANY(%s) AND line.company_id != %s)''', [changed.ids, vals['company_id']])
                    if self.env.cr.fetchone()[0]:
                        raise ValidationError(_('The workcenter company change would invalidate existing garment production lines.'))
        return super().write(vals)


class Workcenter(models.Model):
    _inherit = 'mrp.workcenter'

    def write(self, vals):
        if 'resource_id' in vals:
            self.check_access('write')
            changed = self.filtered(lambda r: r.resource_id.id != vals['resource_id'])
            if changed:
                target = self.env['resource.resource'].browse(vals['resource_id'])
                target.check_access('read')
                lock_references(self.env, [('workcenter', i) for i in changed.ids]
                    + [('resource', i) for i in changed.resource_id.ids + target.ids])
                if target.company_id:
                    self.env['gt.gpr.production.line'].flush_model(['workcenter_id', 'company_id'])
                    self.env.cr.execute('''SELECT EXISTS (SELECT 1 FROM gt_gpr_production_line
                        WHERE workcenter_id = ANY(%s) AND company_id != %s)''', [changed.ids, target.company_id.id])
                    if self.env.cr.fetchone()[0]:
                        raise ValidationError(_('The workcenter resource change would invalidate existing garment production lines.'))
        return super().write(vals)
