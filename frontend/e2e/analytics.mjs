// Walkthrough of Phase 7a (KPI dashboard and reports) against a running stack.
// A server rings up and pays three orders (one with a guest count) and a manager refunds part of one; the owner's
// Today page shows the same net sales the API reports, the Reports page draws the charts and the Sales and Financial
// tabs, a CSV export downloads, the location's business hours and a role template can be edited, and a server
// (no analytics permission) is refused.
// Usage: node e2e/analytics.mjs [baseUrl] [ownerEmail] [ownerPassword] [screenshotDir]
// Expects the demo data (backend/scripts/seed_demo.py).
import { createRequire } from 'node:module';
const { chromium } = createRequire(import.meta.url)('playwright');

const [base = 'http://localhost:4200', email = 'owner@example.com', password = 'demo-password-123', shots = ''] = process.argv.slice(2);
const scale = Number(process.env.SHOT_SCALE ?? 1);
const API = `${base}/api/v1`;
const browser = await chromium.launch();
const errors = [];
const step = (s) => console.log('•', s);
const shot = async (p, name) => { if (!shots) return; await p.waitForTimeout(500); await p.screenshot({ path: `${shots}/${name}.png`, fullPage: true }); };
process.on('uncaughtException', async (e) => {
  console.error('FAILED:', e.message.split('\n').slice(0, 3).join(' | '));
  let n = 0;
  if (shots) for (const c of browser.contexts()) for (const p of c.pages()) await p.screenshot({ path: `${shots}/failure-${++n}.png` }).catch(() => undefined);
  await browser.close();
  process.exit(1);
});
async function json(res, what) {
  if (!res.ok()) throw new Error(`${what}: ${res.status()} ${(await res.text()).slice(0, 300)}`);
  return res.status() === 204 ? null : res.json();
}
function watch(p) {
  p.on('pageerror', (e) => errors.push(e.message));
  p.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource|stripe/i.test(m.text())) errors.push(m.text()); });
  p.on('dialog', (d) => d.accept());
  return p;
}
const money = (c) => (c / 100).toLocaleString('en-CA', { style: 'currency', currency: 'CAD' });
const cid = () => `walk-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;

// ---------- set-up: sales through the POS API ----------
const till = await browser.newContext();
const api = till.request;
const login = await json(await api.post(`${API}/auth/login`, { data: { email, password } }), 'login');
const auth = { Authorization: `Bearer ${login.access_token}` };
const lid = (await json(await api.get(`${API}/locations`, { headers: auth }), 'locations'))[0].id;
const staff = await json(await api.get(`${API}/locations/${lid}/staff-settings`, { headers: auth }), 'staff settings');
const { location_id: _l, ...staffSettings } = staff;
await json(await api.put(`${API}/locations/${lid}/staff-settings`, { headers: auth, data: { ...staffSettings, require_clock_in: false, require_cash_drawer: false } }), 'staff settings');
await json(await api.post(`${API}/devices/register`, { headers: auth, data: { name: 'Reports walkthrough till', location_id: lid, role: 'pos' } }), 'register POS');
const products = await json(await api.get(`${API}/products`, { headers: auth }), 'products');
const pid = (name) => products.find((p) => p.name === name);
const before = await json(await api.get(`${API}/analytics/today`, { headers: auth, params: { location_id: lid } }), 'today before');
const card = (d, key) => d.cards.find((c) => c.key === key);

const server = await json(await api.post(`${API}/auth/pin-login`, { data: { pin: '2222' } }), 'pin login');
const pos = { Authorization: `Bearer ${server.access_token}` };
async function sale(channel, items, extra = {}) {
  let o = await json(await api.post(`${API}/orders`, { headers: pos, data: { channel, items, ...extra } }), 'order');
  o = await json(await api.post(`${API}/orders/${o.id}/send`, { headers: pos, data: {} }), 'send');
  const p = await json(await api.post(`${API}/orders/${o.id}/payments`, { headers: pos, data: {
    client_payment_id: cid(), method: 'cash', amount_cents: o.total_cents, tip_cents: 0 } }), 'pay');
  return { o, p };
}
step('a server rings up three paid orders; a manager refunds $2.00 on one');
const burger = pid('Ember Burger');
const doneness = (await json(await api.get(`${API}/modifier-groups`, { headers: auth }), 'groups'));
const mod = (g, n) => doneness.find((x) => x.name === g).modifiers.find((m) => m.name === n).id;
await sale('dine_in', [{ product_id: burger.id, modifiers: [{ modifier_id: mod('Doneness', 'Medium') }, { modifier_id: mod('Side', 'Fries') }] },
  { product_id: pid('House Lager').id }], { guest_count: 2 });
await sale('takeout', [{ product_id: pid('Poutine').id }, { product_id: pid('Sparkling Water').id }]);
const third = await sale('takeout', [{ product_id: pid('Butter Tart').id, quantity: 2 }]);
await json(await api.post(`${API}/payments/${third.p.payment.id}/refunds`, { headers: pos, data: {
  client_refund_id: cid(), amount_cents: 200, reason: 'Walkthrough', approval: { pin: '1111' } } }), 'refund');

const after = await json(await api.get(`${API}/analytics/today`, { headers: auth, params: { location_id: lid } }), 'today after');
const net = card(after, 'net_sales').value;
if (card(after, 'transactions').value !== card(before, 'transactions').value + 3) throw new Error('transactions did not go up by 3');
step(`the API reports net sales of ${money(net)} today`);

step('a server is refused analytics');
const refused = await api.get(`${API}/analytics/dashboard`, { headers: pos, params: { location_id: lid } });
if (refused.status() !== 403) throw new Error(`server should get 403, got ${refused.status()}`);

// ---------- the owner's back office ----------
const ctx = await browser.newContext({ viewport: { width: 1400, height: 950 }, deviceScaleFactor: scale, acceptDownloads: true });
const admin = watch(await ctx.newPage());
await admin.goto(`${base}/admin/login`);
await admin.getByLabel('Email').fill(email);
await admin.getByLabel('Password').fill(password);
await admin.getByRole('button', { name: 'Sign in' }).click();
step('Today: KPI cards, sales by hour against last week, what needs attention, the kitchen and staff');
await admin.getByRole('heading', { name: 'Today' }).waitFor();
const netCard = admin.locator('[data-kpi=net_sales]');
await netCard.waitFor();
const shown = (await netCard.locator('.fs-4').innerText()).trim();
if (shown !== money(net)) throw new Error(`Today shows ${shown}, API says ${money(net)}`);
await admin.getByText('Needs attention').waitFor();
await admin.getByText(/refunds today/).waitFor();
await admin.locator('canvas').first().waitFor();
await shot(admin, 'p7-01-today');

step('Reports: last 7 days against the previous 7, with charts');
await admin.getByRole('link', { name: 'Reports' }).first().click();
await admin.getByRole('heading', { name: 'Reports' }).waitFor();
await admin.locator('[data-testid=report-meta]').waitFor();
await admin.locator('[data-kpi=gross_sales]').waitFor();
await admin.locator('[data-kpi=food_cost_percent]').waitFor();
await shot(admin, 'p7-02-reports-overview');

step('Today only, dine-in filter: costs are hidden, sales narrow');
await admin.getByLabel('Period', { exact: true }).selectOption('today');
await admin.locator('label[for=ch-dine_in]').click();
await admin.locator('[data-kpi=labour_cost_percent]', { hasText: 'Not available with a channel' }).waitFor();
await admin.locator('label[for=ch-dine_in]').click();

step('Sales tab: summary, categories, channels, servers and every item');
await admin.locator('.nav-tabs button', { hasText: 'Sales' }).click();
await admin.getByText('All items').waitFor();
const tableNet = (await admin.locator('tr[data-kpi=net_sales] td').nth(1).innerText()).trim();
if (tableNet !== money(net)) throw new Error(`Sales tab shows ${tableNet}, API says ${money(net)}`);
await shot(admin, 'p7-03-reports-sales');

step('CSV export downloads with the same net sales');
const [download] = await Promise.all([admin.waitForEvent('download'), admin.getByRole('button', { name: 'CSV' }).click()]);
const csv = await (await import('node:fs/promises')).readFile(await download.path(), 'utf8');
const row = csv.split(/\r?\n/).find((l) => l.startsWith('Net sales,'));
if (!row || Math.round(Number(row.split(',')[1]) * 100) !== net) throw new Error(`CSV net sales row: ${row}`);

step('Financial tab: estimates with their notes');
await admin.locator('.nav-tabs button', { hasText: 'Financial' }).click();
await admin.getByText(/operational estimates/).waitFor();
await admin.locator('[data-kpi=gross_profit]').waitFor();
await shot(admin, 'p7-04-reports-financial');

step('Locations: business hours editor (Friday runs to midnight)');
await admin.getByRole('link', { name: 'Locations & taxes' }).click();
await admin.getByRole('button', { name: /^Edit/ }).first().click();
await admin.getByLabel('Friday closes').waitFor();
await shot(admin, 'p7-05-business-hours');
await admin.getByRole('button', { name: 'Cancel' }).click();

step('Roles: start a new role from the Kitchen manager template');
await admin.getByRole('link', { name: 'Roles' }).click();
await admin.getByRole('button', { name: 'Add role' }).click();
await admin.getByLabel('Start from a template').selectOption('Kitchen manager');
await admin.getByLabel('Department', { exact: true }).waitFor();
if ((await admin.getByLabel('Name', { exact: true }).inputValue()) !== 'Kitchen manager') throw new Error('template did not fill the form');
await shot(admin, 'p7-06-role-template');
await admin.getByRole('button', { name: 'Cancel' }).click();

await json(await api.put(`${API}/locations/${lid}/staff-settings`, { headers: auth, data: staffSettings }), 'restore staff settings');
await browser.close();
if (errors.length) { console.error('Browser errors:\n' + errors.join('\n')); process.exit(1); }
console.log('OK: Phase 7a walkthrough passed');
