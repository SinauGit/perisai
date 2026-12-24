import re
from datetime import datetime
from html import unescape

from lxml import html as lxml_html
from markupsafe import Markup, escape

from odoo import _, api, fields, models, tools

QTY_RE = re.compile(r'^[ \t]*QTY[ \t]*:[ \t]*(.+?)[ \t]*=[ \t]*(\d+(?:[.,]\d+)?)[ \t]*$', re.I | re.M)
DATE_RE = re.compile(r'^[ \t]*TANGGAL[ \t]*:[ \t]*(\d{1,2}/\d{1,2}/\d{4})[ \t]*$', re.I | re.M)
CODE_PREFIX_RE = re.compile(r'^\[[^\]]*\]\s*')
QUOTE_XPATH = './/blockquote | .//*[@data-o-mail-quote] | .//*[contains(@class, "gmail_quote")]'
OUTLOOK_XPATH = './/*[@id="appendonsend" or @id="divRplyFwdMsg"]'


def _normalize(value):
    return ' '.join((value or '').split()).lower()


def _email_body_to_text(body):
    if not body or not body.strip():
        return ''
    root = lxml_html.fragment_fromstring(body, create_parent='div')
    for marker in root.xpath(OUTLOOK_XPATH):
        parent = marker.getparent()
        if parent is None:
            continue
        for sibling in list(marker.itersiblings()):
            parent.remove(sibling)
        marker.tail = None
        parent.remove(marker)
    for node in root.xpath(QUOTE_XPATH):
        if node.getparent() is not None:
            node.drop_tree()
    html = lxml_html.tostring(root, encoding='unicode')
    html = re.sub(r'(?i)<\s*br\s*/?>|</\s*(?:p|div|li|tr)\s*>', '\n', html)
    return unescape(re.sub(r'<[^>]+>', '', html)).replace('\xa0', ' ')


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

    def _find_email_change_line(self, value):
        self.ensure_one()
        lines = self.order_line.filtered(lambda l: not l.display_type and l.product_id)
        key = _normalize(value)
        matches = lines.filtered(lambda l: _normalize(l.product_id.default_code) == key)
        if matches:
            return matches
        name_key = _normalize(CODE_PREFIX_RE.sub('', value))
        lang = self.partner_id.lang

        def full_names(line):
            product = line.product_id
            names = [product.display_name, product.with_context(lang=lang).display_name, (line.name or '').split('\n')[0]]
            return {_normalize(CODE_PREFIX_RE.sub('', n)) for n in names if n}

        matches = lines.filtered(lambda l: name_key in full_names(l))
        if matches:
            return matches
        return lines.filtered(
            lambda l: name_key in (_normalize(l.product_id.name), _normalize(l.product_id.with_context(lang=lang).name))
        )

    def _process_email_change(self, message):
        self.ensure_one()
        text = _email_body_to_text(message.body)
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
            order_lines = self._find_email_change_line(code)
            if len(order_lines) != 1:
                errors.append(_('Produk %s tidak ditemukan atau ganda di SO.', code))
                continue
            if order_lines.id in seen:
                continue
            seen.add(order_lines.id)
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