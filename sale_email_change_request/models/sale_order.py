import re
from datetime import datetime
from html import unescape

from markupsafe import Markup, escape

from odoo import _, api, fields, models, tools

QTY_RE = re.compile(r'^[ \t]*QTY[ \t]*:[ \t]*(.+?)[ \t]*=[ \t]*(\d+(?:[.,]\d+)?)[ \t]*$', re.I | re.M)
DATE_RE = re.compile(r'^[ \t]*TANGGAL[ \t]*:[ \t]*(\d{1,2}/\d{1,2}/\d{4})[ \t]*$', re.I | re.M)


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    email_change_ids = fields.One2many('sale.email.change', 'order_id', string='Usulan Email')
    email_change_pending_count = fields.Integer(compute='_compute_email_change_pending_count')

    @api.depends('email_change_ids.state')
    def _compute_email_change_pending_count(self):
        for order in self:
            order.email_change_pending_count = len(
                order.email_change_ids.filtered(lambda c: c.state == 'pending')
            )

    @api.returns('mail.message', lambda value: value.id)
    def message_post(self, **kwargs):
        message = super().message_post(**kwargs)
        if message.message_type == 'email':
            for order in self:
                order._process_email_change(message)
        return message

    def _email_change_note(self, lines):
        body = Markup('<br/>').join(escape(line) for line in lines)
        self.sudo().message_post(body=body, message_type='comment', subtype_xmlid='mail.mt_note')

    def _process_email_change(self, message):
        self.ensure_one()
        html = re.sub(r'(?i)<\s*br\s*/?>|</\s*(?:p|div|li|tr)\s*>', '\n', message.body or '')
        text = unescape(re.sub(r'<[^>]+>', '', html))
        qty_matches = QTY_RE.findall(text)
        date_match = DATE_RE.search(text)
        if not qty_matches and not date_match:
            return
        if self.state != 'sale':
            return

        sender = tools.email_normalize(message.email_from)
        partner = self.partner_id
        commercial = partner.commercial_partner_id
        partners = partner | partner.child_ids | commercial | commercial.child_ids
        allowed = {tools.email_normalize(p.email) for p in partners if p.email}
        if not sender or sender not in allowed:
            self._email_change_note([
                _('Usulan perubahan dari email diabaikan: pengirim %s tidak dikenali.', message.email_from or '-')
            ])
            return

        errors = []
        line_vals = []
        seen = set()
        for code, qty in qty_matches:
            code = code.strip()
            key = code.lower()
            if key in seen:
                continue
            seen.add(key)
            order_lines = self.order_line.filtered(
                lambda l, k=key: not l.display_type and (l.product_id.default_code or '').lower() == k
            )
            if len(order_lines) != 1:
                errors.append(_('Produk %s tidak ditemukan atau ganda di SO.', code))
                continue
            qty_new = float(qty.replace(',', '.'))
            if qty_new <= 0:
                errors.append(_('Qty produk %s tidak valid.', code))
                continue
            line_vals.append((0, 0, {
                'order_line_id': order_lines.id,
                'qty_old': order_lines.product_uom_qty,
                'qty_new': qty_new,
            }))

        new_date = False
        if date_match:
            try:
                new_date = datetime.strptime(date_match.group(1), '%d/%m/%Y').date()
            except ValueError:
                errors.append(_('Format TANGGAL tidak valid: %s', date_match.group(1)))

        if errors:
            self._email_change_note([_('Usulan perubahan dari email tidak dibuat:')] + errors)
            return
        if not line_vals and not new_date:
            return

        self.env['sale.email.change'].sudo().create({
            'order_id': self.id,
            'message_id': message.id,
            'email_from': message.email_from,
            'new_date': new_date or False,
            'line_ids': line_vals,
        })
