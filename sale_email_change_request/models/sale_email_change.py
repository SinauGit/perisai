from datetime import datetime, time

from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class SaleEmailChange(models.Model):
    _name = 'sale.email.change'
    _description = 'Usulan Perubahan dari Email'
    _order = 'id desc'
    _rec_name = 'order_id'

    order_id = fields.Many2one('sale.order', required=True, ondelete='cascade', index=True)
    message_id = fields.Many2one('mail.message', ondelete='set null')
    email_from = fields.Char()
    new_date = fields.Date()
    state = fields.Selection(
        [('pending', 'Menunggu'), ('approved', 'Disetujui'), ('rejected', 'Ditolak')],
        default='pending',
        required=True,
    )
    line_ids = fields.One2many('sale.email.change.line', 'change_id')
    summary = fields.Char(compute='_compute_summary')

    @api.depends('line_ids.qty_old', 'line_ids.qty_new', 'line_ids.product_id', 'new_date')
    def _compute_summary(self):
        for rec in self:
            parts = [
                '%s: %g → %g' % (line.product_id.display_name, line.qty_old, line.qty_new)
                for line in rec.line_ids
            ]
            if rec.new_date:
                parts.append(_('Tanggal: %s', rec.new_date.strftime('%d/%m/%Y')))
            rec.summary = '; '.join(parts)

    def _check_pending(self):
        self.ensure_one()
        if self.state != 'pending':
            raise UserError(_('Usulan ini sudah diproses.'))

    def action_approve(self):
        for rec in self:
            rec._check_pending()
            order = rec.order_id
            if order.state != 'sale' or order.locked:
                raise UserError(_('Persetujuan hanya bisa dilakukan pada SO berstatus Sales Order yang tidak terkunci.'))
            for line in rec.line_ids:
                line.order_line_id.sudo().product_uom_qty = line.qty_new
            if rec.new_date:
                scheduled = datetime.combine(rec.new_date, time(12, 0))
                pickings = order.sudo().picking_ids.filtered(lambda p: p.state not in ('done', 'cancel'))
                pickings.write({'scheduled_date': scheduled})
            rec.state = 'approved'
            order.message_post(
                body=Markup('<br/>').join([escape(_('Usulan perubahan dari email disetujui:')), escape(rec.summary or '')]),
                message_type='comment',
                subtype_xmlid='mail.mt_note',
            )
        return True

    def action_reject(self):
        for rec in self:
            rec._check_pending()
            rec.state = 'rejected'
            rec.order_id.message_post(
                body=Markup('<br/>').join([escape(_('Usulan perubahan dari email ditolak:')), escape(rec.summary or '')]),
                message_type='comment',
                subtype_xmlid='mail.mt_note',
            )
        return True


class SaleEmailChangeLine(models.Model):
    _name = 'sale.email.change.line'
    _description = 'Baris Usulan Perubahan dari Email'

    change_id = fields.Many2one('sale.email.change', required=True, ondelete='cascade', index=True)
    order_line_id = fields.Many2one('sale.order.line', required=True, ondelete='cascade')
    product_id = fields.Many2one('product.product', related='order_line_id.product_id', store=True)
    qty_old = fields.Float(digits='Product Unit of Measure')
    qty_new = fields.Float(digits='Product Unit of Measure')
