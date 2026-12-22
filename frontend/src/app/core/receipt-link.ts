import qrcode from 'qrcode-generator';
import { Receipt } from './models';

/** QR receipts for sales made offline.
 *
 *  The link is `<app>/r/<code>#<receipt>`. The code is 128 random bits made on the tablet; once the sale uploads,
 *  Tablyx finds the receipt by it. The receipt itself rides in the fragment (after `#`), which the browser never
 *  sends to a server, so the customer's phone shows it straight away even while the tablet is still offline. */

/** The receipt in short form: what a customer needs to see, nothing internal (no ids, staff or tablet details). */
interface Packed {
  v: 1;
  b: [string, string[], string | null, string | null, string | null];  // name, address, phone, GST/HST, QST
  f?: string | null;  // receipt footer
  n: number;  // order number
  c: number;  // sold at, unix seconds
  m?: string | null;  // customer name
  d?: 'h' | 'g' | null;  // here or to go
  i: [number, string, string | null, string[], number][];  // quantity, name, variant, modifiers, line total
  s: number;  // subtotal
  x: [string, string, number][];  // taxes: name, rate, amount
  t: number;  // total
  r: number;  // cash rounding
  p: number;  // cash tendered
  g: number;  // change
}

/** A random receipt code: 16 bytes, URL-safe base64 (22 characters). */
export function newReceiptCode(): string {
  return toB64Url(crypto.getRandomValues(new Uint8Array(16)));
}

/** Keep a QR code easy to scan from a tablet screen: about version 25 at the most. */
const MAX_LINK = 1400;

export function receiptLink(origin: string, code: string, r: Receipt): string {
  const base = `${origin.replace(/\/$/, '')}/r/${code}`;
  const full = pack(r, true);
  for (const p of [full, { ...full, f: null, i: full.i.map(([q, n, v, , tot]) => [q, n, v, [], tot] as Packed['i'][number]) }]) {
    const link = `${base}#${toB64Url(new TextEncoder().encode(JSON.stringify(p)))}`;
    if (link.length <= MAX_LINK) return link;
  }
  return base;  // a very long order: the link works once the sale has uploaded
}

function pack(r: Receipt, withMods: boolean): Packed {
  const cash = r.payments.find((p) => p.method === 'cash');
  const b = r.business;
  return {
    v: 1, b: [b.name, b.address, b.phone, b.gst_hst_number, b.qst_number], f: r.footer,
    n: r.order.number, c: Math.round(new Date(r.order.closed_at ?? r.order.opened_at).getTime() / 1000),
    m: r.order.customer_name ?? null, d: r.order.dine_option === 'here' ? 'h' : r.order.dine_option === 'to_go' ? 'g' : null,
    i: r.items.map((i) => [i.quantity, i.name, i.variant_name, withMods ? i.modifiers : [], i.line_total_cents]),
    s: r.subtotal_cents, x: r.taxes.map((t) => [t.name, t.rate_percent, t.amount_cents]), t: r.total_cents,
    r: cash?.rounding_cents ?? 0, p: cash?.tendered_cents ?? 0, g: cash?.change_cents ?? 0,
  };
}

/** The receipt in a link's fragment, or null when there is none or it cannot be read. */
export function receiptFromFragment(fragment: string): Receipt | null {
  if (!fragment) return null;
  try {
    const p = JSON.parse(new TextDecoder().decode(fromB64Url(fragment))) as Packed;
    if (p.v !== 1 || !Array.isArray(p.i)) return null;
    const at = new Date(p.c * 1000).toISOString();
    return {
      business: { name: p.b[0], legal_name: null, address: p.b[1] ?? [], phone: p.b[2], gst_hst_number: p.b[3], qst_number: p.b[4] },
      header: null, footer: p.f ?? null,
      order: { id: '', number: p.n, channel: 'takeout', status: 'closed', opened_at: at, closed_at: at, guest_count: null, table_id: null,
        customer_name: p.m ?? null, dine_option: p.d === 'h' ? 'here' : p.d === 'g' ? 'to_go' : null },
      items: p.i.map(([quantity, name, variant_name, modifiers, line_total_cents]) => ({ quantity, name, variant_name, modifiers, line_total_cents })),
      subtotal_cents: p.s, discount_cents: 0, discount_reason: null,
      taxes: p.x.map(([name, rate_percent, amount_cents]) => ({ name, rate_percent, amount_cents })),
      total_cents: p.t, tip_cents: 0, paid_cents: p.t, refunded_cents: 0, balance_due_cents: 0,
      payments: [{ method: 'cash', amount_cents: p.t, tip_cents: 0, tendered_cents: p.p, change_cents: p.g, rounding_cents: p.r,
        cash_cents: p.t + p.r, card_brand: null, card_last4: null, card_network: null, wallet: null, entry_mode: null, receipt: null,
        refunded_cents: 0, split_label: null, at }],
    };
  } catch {
    return null;
  }
}

/** A QR code as an SVG image (data URL), drawn on the device: no internet needed. */
export function qrSvg(text: string): string {
  const qr = qrcode(0, 'L');  // the smallest version that fits; low error correction keeps it scannable on a screen
  qr.addData(text, 'Byte');
  qr.make();
  return 'data:image/svg+xml;utf8,' + encodeURIComponent(qr.createSvgTag({ cellSize: 4, margin: 4, scalable: true }));
}

function toB64Url(bytes: Uint8Array): string {
  let s = '';
  bytes.forEach((b) => (s += String.fromCharCode(b)));
  return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function fromB64Url(s: string): Uint8Array {
  const b = atob(s.replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((s.length + 3) % 4));
  return Uint8Array.from(b, (c) => c.charCodeAt(0));
}
