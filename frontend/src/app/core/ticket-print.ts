/* Kitchen tickets and receipts printed straight from the tablet to a USB or Bluetooth printer (offline cash mode).
 * Same layout and printer commands as the server's chits (backend app/modules/kitchen/printing.py). */
import { Receipt } from './models';

export interface DocLine { text: string; size: 'normal' | 'large'; align: 'left' | 'center' }
const line = (text: string, size: DocLine['size'] = 'normal', align: DocLine['align'] = 'left'): DocLine => ({ text, size, align });

export interface TicketItem { name: string; variant_name: string | null; quantity: number; modifiers: string[]; notes: string | null }

export function ticketDocument(t: { station: string; number: number; customerName: string | null; dineOption: 'here' | 'to_go' | null;
  at: Date; staff: string | null; items: TicketItem[] }): DocLine[] {
  const doc = [line(t.station.toUpperCase(), 'large', 'center'), line(`#${t.number}`, 'large', 'center'),
    line('TAKEOUT' + (t.customerName ? `  ${t.customerName}` : ''))];
  if (t.dineOption) doc.push(line(t.dineOption === 'here' ? 'EAT HERE' : 'TO GO', 'large', 'center'));
  doc.push(line(`Fired ${hhmm(t.at)}` + (t.staff ? `  ${t.staff}` : '') + '  (offline)'), line('-'));
  for (const it of t.items) {
    doc.push(line(`${it.quantity} x ${it.name}${it.variant_name ? ` (${it.variant_name})` : ''}`, 'large'));
    for (const m of it.modifiers) doc.push(line(`    - ${m}`));
    if (it.notes) doc.push(line(`    * ${it.notes}`));
  }
  return doc;
}

export function receiptDocument(r: Receipt, width: number): DocLine[] {
  const money = (c: number) => (c < 0 ? '-' : '') + '$' + (Math.abs(c) / 100).toFixed(2);
  const lr = (a: string, b: string) => line(a.slice(0, Math.max(1, width - b.length - 1)).padEnd(width - b.length) + b);
  const doc = [line(r.business.name, 'large', 'center')];
  r.business.address.forEach((a) => doc.push(line(a, 'normal', 'center')));
  if (r.business.phone) doc.push(line(r.business.phone, 'normal', 'center'));
  if (r.header) doc.push(line(r.header, 'normal', 'center'));
  doc.push(line('-'), line(`Order #${r.order.number}`, 'large', 'center'));
  const sub = [r.order.dine_option === 'here' ? 'Eat here' : r.order.dine_option === 'to_go' ? 'To go' : 'Takeout', r.order.customer_name].filter(Boolean).join(' · ');
  doc.push(line(sub, 'normal', 'center'), line(new Date(r.order.closed_at ?? r.order.opened_at).toLocaleString(), 'normal', 'center'), line('-'));
  for (const it of r.items) {
    doc.push(lr(`${it.quantity} x ${it.name}${it.variant_name ? ` (${it.variant_name})` : ''}`, money(it.line_total_cents)));
    it.modifiers.forEach((m) => doc.push(line(`    ${m}`)));
  }
  doc.push(line('-'), lr('Subtotal', money(r.subtotal_cents)));
  r.taxes.forEach((t) => doc.push(lr(`${t.name} ${Number(t.rate_percent)}%`, money(t.amount_cents))));
  doc.push(lr('TOTAL', money(r.total_cents)));
  for (const p of r.payments) {
    if (p.rounding_cents) doc.push(lr('Cash rounding', money(p.rounding_cents)));
    if (p.tendered_cents !== null) doc.push(lr('Cash', money(p.tendered_cents)), lr('Change', money(p.change_cents ?? 0)));
  }
  doc.push(line('-'));
  if (r.business.gst_hst_number) doc.push(line(`GST/HST ${r.business.gst_hst_number}`, 'normal', 'center'));
  if (r.business.qst_number) doc.push(line(`QST ${r.business.qst_number}`, 'normal', 'center'));
  if (r.footer) doc.push(line(r.footer, 'normal', 'center'));
  return doc;
}

function hhmm(d: Date) { return d.toTimeString().slice(0, 5); }

export function columns(paperWidthMm: number) { return paperWidthMm <= 58 ? 32 : 48; }

function wrap(text: string, width: number): string[] {
  const out: string[] = [];
  let cur = '';
  for (let word of text.split(' ')) {
    while (word.length > width) { if (cur) { out.push(cur); cur = ''; } out.push(word.slice(0, width)); word = word.slice(width); }
    if (!cur) cur = word;
    else if (cur.length + 1 + word.length <= width) cur += ' ' + word;
    else { out.push(cur); cur = word; }
  }
  out.push(cur);
  return out;
}

// Windows-1252: Latin-1 plus a few typographic characters; anything else prints as '?'.
const CP1252: Record<string, number> = { '€': 0x80, '‚': 0x82, 'ƒ': 0x83, '„': 0x84, '…': 0x85, '‘': 0x91, '’': 0x92, '“': 0x93, '”': 0x94,
  '•': 0x95, '–': 0x96, '—': 0x97, 'œ': 0x9c, 'Œ': 0x8c, 'Ÿ': 0x9f };
function encode(text: string): number[] {
  return [...text].map((ch) => { const c = ch.codePointAt(0)!; return c < 0x80 || (c >= 0xa0 && c <= 0xff) ? c : CP1252[ch] ?? 0x3f; });
}

const ESC = 0x1b, GS = 0x1d;

export function toEscpos(doc: DocLine[], paperWidthMm: number): Uint8Array {
  const width = columns(paperWidthMm);
  const out = [ESC, 0x40, ESC, 0x74, 0x10];  // initialise; code page 16 = WPC1252
  for (const ln of doc) {
    const big = ln.size === 'large';
    if (ln.text === '-') { out.push(ESC, 0x61, 0, GS, 0x21, 0, ESC, 0x45, 0, ...encode('-'.repeat(width)), 0x0a); continue; }
    out.push(ESC, 0x61, ln.align === 'center' ? 1 : 0, GS, 0x21, big ? 0x11 : 0, ESC, 0x45, big ? 1 : 0);
    for (const part of wrap(ln.text, big ? width / 2 : width)) out.push(...encode(part), 0x0a);
  }
  out.push(GS, 0x21, 0, ESC, 0x45, 0, ESC, 0x61, 0, ESC, 0x64, 4, GS, 0x56, 0x42, 0);  // feed, partial cut
  return new Uint8Array(out);
}

export function toStarprnt(doc: DocLine[], paperWidthMm: number): Uint8Array {
  const width = columns(paperWidthMm);
  const out = [ESC, 0x40, ESC, GS, 0x74, 0x20];  // initialise; code page 32 = Windows-1252
  for (const ln of doc) {
    const big = ln.size === 'large';
    if (ln.text === '-') { out.push(ESC, GS, 0x61, 0, ESC, 0x69, 0, 0, ESC, 0x46, ...encode('-'.repeat(width)), 0x0a); continue; }
    out.push(ESC, GS, 0x61, ln.align === 'center' ? 1 : 0, ESC, 0x69, big ? 1 : 0, big ? 1 : 0, ESC, big ? 0x45 : 0x46);
    for (const part of wrap(ln.text, big ? width / 2 : width)) out.push(...encode(part), 0x0a);
  }
  out.push(ESC, 0x69, 0, 0, ESC, 0x46, ESC, GS, 0x61, 0, ESC, 0x64, 3);
  return new Uint8Array(out);
}

export function render(doc: DocLine[], commandSet: 'escpos' | 'starprnt', paperWidthMm: number): Uint8Array {
  return commandSet === 'starprnt' ? toStarprnt(doc, paperWidthMm) : toEscpos(doc, paperWidthMm);
}
