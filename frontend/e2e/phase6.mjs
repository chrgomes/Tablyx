// Walkthrough of Phase 6 (inventory, customers & loyalty, staff time and cash drawers) against a running stack.
// A server clocks in, opens the till's cash drawer, rings up a counter order for a new customer and takes cash;
// stock drops when the order is sent to the kitchen; the customer earns a stamp; a reward is redeemed; the drawer
// is closed with a blind count; the back office shows stock, customers, timesheets, tips and over/short.
// Usage: node e2e/phase6.mjs [baseUrl] [ownerEmail] [ownerPassword] [screenshotDir]
// Expects the demo data (backend/scripts/seed_demo.py: stock, recipes and the stamp card).
import { createRequire } from 'node:module';
const { chromium } = createRequire(import.meta.url)('playwright');

const [base = 'http://localhost:4200', email = 'owner@example.com', password = 'demo-password-123', shots = ''] = process.argv.slice(2);
const scale = Number(process.env.SHOT_SCALE ?? 1);
const API = `${base}/api/v1`;
const browser = await chromium.launch();
const errors = [];
const step = (s) => console.log('•', s);
const shot = async (p, name) => { if (!shots) return; await p.waitForTimeout(400); await p.screenshot({ path: `${shots}/${name}.png`, fullPage: true }); };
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

// ---------- set-up ----------
const till = await browser.newContext({ viewport: { width: 1360, height: 900 }, deviceScaleFactor: scale });
const api = till.request;
const login = await json(await api.post(`${API}/auth/login`, { data: { email, password } }), 'login');
const auth = { Authorization: `Bearer ${login.access_token}` };
const lid = (await json(await api.get(`${API}/locations`, { headers: auth }), 'locations'))[0].id;
const settings = await json(await api.get(`${API}/locations/${lid}/staff-settings`, { headers: auth }), 'staff settings');
const { location_id: _l, ...original } = settings;
step('turn on "clock in required" and "cash needs an open drawer" for this walkthrough (restored at the end)');
await json(await api.put(`${API}/locations/${lid}/staff-settings`, { headers: auth, data: { ...original, require_clock_in: true, require_cash_drawer: true } }), 'staff settings on');
await json(await api.post(`${API}/devices/register`, { headers: auth, data: { name: 'Front counter', location_id: lid, role: 'pos' } }), 'register POS');
const stockOf = async (name) => {
  const items = await json(await api.get(`${API}/inventory/items`, { headers: auth, params: { location_id: lid } }), 'items');
  return Number(items.find((i) => i.name === name).on_hand);
};
const potatoesBefore = await stockOf('Potatoes');
const curdsBefore = await stockOf('Cheese curds');

// ---------- POS: clock in, open the drawer ----------
const pos = watch(await till.newPage());
step('server unlocks the POS: clock-in is required before taking orders');
await pos.goto(`${base}/pos`);
await pos.getByText('Enter your PIN').waitFor();
for (const d of '2222') await pos.getByRole('button', { name: d, exact: true }).click();
await pos.getByRole('button', { name: 'Enter' }).click();
await pos.locator('[data-test=clock-banner]').waitFor();
await shot(pos, 'p6-01-clock-in-required');
await pos.locator('[data-test=clock-banner]').getByRole('button', { name: 'Clock in' }).click();
await pos.locator('[data-test=clock-banner]').waitFor({ state: 'detached' });

step('cash is refused until the drawer is open; open it with a $200 float');
await pos.locator('[data-test=nav-drawer]').click();
await pos.locator('[data-test=drawer-float]').fill('200');
await pos.locator('[data-test=drawer-open]').click();
await pos.locator('[data-test=pay-in]').waitFor();

step('a pay-out for ice needs a manager PIN');
await pos.locator('[data-test=pay-out]').click();
await pos.locator('[data-test=cash-amount]').fill('12.50');
await pos.locator('[data-test=cash-reason]').fill('Bag of ice');
await pos.locator('[data-test=cash-save]').click();
await pos.getByText('Manager approval').waitFor();
for (const d of '1111') await pos.getByRole('dialog').getByRole('button', { name: d, exact: true }).click();
await pos.getByRole('dialog').getByRole('button', { name: 'Enter' }).click();
await pos.getByRole('cell', { name: 'Bag of ice' }).waitFor();
await shot(pos, 'p6-02-drawer-open');

// ---------- POS: counter order with a new customer ----------
step('takeout order: Poutine, then add a new customer from the ticket');
await pos.locator('a', { hasText: 'Takeout' }).click();
await pos.getByRole('button', { name: /Poutine/ }).first().click();
await pos.locator('[data-test=add-customer]:not([disabled])').click();
const cname = `Chloe ${Date.now().toString().slice(-5)}`;
await pos.locator('[data-test=customer-search]').fill(cname);
await pos.locator('[data-test=new-customer]').click();
await pos.locator('[data-test=nc-phone]').fill(`416555${Date.now().toString().slice(-4)}`);
await pos.locator('[data-test=nc-save]').click();
await pos.locator('[data-test=customer-name]', { hasText: cname }).waitFor();
await pos.locator('[data-test=stamps]').waitFor();
await shot(pos, 'p6-03-customer-attached');

step('send to the kitchen: potatoes and cheese curds drop by the recipe amounts');
await pos.locator('[data-test=send]').click();
await pos.getByText('Sent to kitchen').waitFor();
const potatoesAfter = await stockOf('Potatoes');
const curdsAfter = await stockOf('Cheese curds');
if (Math.abs(potatoesBefore - potatoesAfter - 0.3) > 1e-6 || Math.abs(curdsBefore - curdsAfter - 0.1) > 1e-6)
  throw new Error(`stock did not drop by the recipe: potatoes ${potatoesBefore}→${potatoesAfter}, curds ${curdsBefore}→${curdsAfter}`);

step('pay cash: the sale goes into the drawer and the customer earns a stamp');
await pos.locator('[data-test=pay]').click();
const dlg = pos.getByRole('dialog');
await dlg.getByRole('button', { name: 'Pay in full' }).click();
await dlg.getByRole('button', { name: 'No tip' }).click();
await dlg.getByRole('button', { name: /Cash/ }).click();
await dlg.getByRole('button', { name: 'Take cash' }).click();
await dlg.getByText('Paid', { exact: true }).waitFor();
await dlg.getByRole('button', { name: /Done|Close/ }).first().click();
const cust = (await json(await api.get(`${API}/customers`, { headers: auth, params: { q: cname } }), 'customer search')).items[0];
const detail = await json(await api.get(`${API}/customers/${cust.id}`, { headers: auth }), 'customer');
if (detail.loyalty?.stamps !== 1) throw new Error(`expected 1 stamp, got ${JSON.stringify(detail.loyalty)}`);

step('the manager tops the card up to a reward (back-office adjustment, audited)');
await json(await api.post(`${API}/customers/${cust.id}/loyalty/adjust`, { headers: auth, data: { stamps: 7, note: 'Paper card transferred' } }), 'adjust');

step('next visit: Butter Tart + Poutine, find the customer by phone and redeem the free tart');
await pos.locator('a', { hasText: 'Takeout' }).click();
await pos.getByRole('button', { name: /Butter Tart/ }).first().click();
await pos.getByRole('button', { name: /Poutine/ }).first().click();
await pos.locator('[data-test=add-customer]:not([disabled])').click();
await pos.locator('[data-test=customer-search]').fill(cname.split(' ')[1]);
await pos.locator('[data-test=customer-result]', { hasText: cname }).click();
await pos.locator('[data-test=redeem]').click();
await pos.getByText('Reward applied').waitFor();
await pos.locator('.totals', { hasText: 'free burger or butter tart' }).waitFor();
await shot(pos, 'p6-04-reward-redeemed');
await pos.locator('[data-test=pay]').click();
await dlg.getByRole('button', { name: 'Pay in full' }).click();
await dlg.getByRole('button', { name: 'No tip' }).click();
await dlg.getByRole('button', { name: /Cash/ }).click();
await dlg.getByRole('button', { name: 'Take cash' }).click();
await dlg.getByText('Paid', { exact: true }).waitFor();
await dlg.getByRole('button', { name: /Done|Close/ }).first().click();

step('close the drawer with a blind count that is $5 short');
await pos.locator('[data-test=nav-drawer]').click();
const expected = (await json(await api.get(`${API}/cash-drawers`, { headers: auth, params: { location_id: lid, status: 'open' } }), 'drawers'))[0].expected_cents;
let left = expected - 500;
await pos.locator('[data-test=drawer-close]').click();
for (const [key, cents] of [['10000', 10000], ['2000', 2000], ['500', 500], ['100', 100], ['25', 25], ['5', 5]]) {
  const n = Math.floor(left / cents); left -= n * cents;
  if (n) await pos.locator(`[data-test=count-${key}]`).fill(String(n));
}
if (left) await pos.getByLabel('Coin rolls in dollars').fill((left / 100).toFixed(2));  // no pennies: odd cents go in as rolls
await shot(pos, 'p6-05-blind-count');
await pos.locator('[data-test=count-submit]').click();
await pos.locator('[data-test=drawer-closed]', { hasText: 'Short' }).getByText('$5.00').waitFor();
await shot(pos, 'p6-06-drawer-short');

step('clock out, declaring cash tips');
await pos.locator('[data-test=clock-button]').click();
await pos.locator('[data-test=clock-out]').click();
await pos.locator('[data-test=declared-tips]').fill('8');
await pos.locator('[data-test=clock-out-confirm]').click();
await pos.getByText('Enter your PIN').waitFor();

// ---------- back office ----------
const admin = watch(await (await browser.newContext({ viewport: { width: 1360, height: 900 }, deviceScaleFactor: scale })).newPage());
step('owner reviews inventory: stock with low-stock alerts, the ledger and food cost');
await admin.goto(`${base}/admin/login`);
await admin.getByLabel('Email').fill(email);
await admin.getByLabel('Password').fill(password);
await admin.getByRole('button', { name: 'Sign in' }).click();
await admin.getByRole('link', { name: 'Inventory' }).click();
await admin.getByText('Cheese curds').first().waitFor();
await shot(admin, 'p6-07-inventory-stock');
await admin.locator('.nav-tabs a', { hasText: 'Stock history' }).click();
await admin.locator('td .badge', { hasText: 'Sold' }).first().waitFor();
await shot(admin, 'p6-08-stock-history');
await admin.locator('.nav-tabs a', { hasText: 'Recipes & food cost' }).click();
await admin.getByText('Ember Burger').first().waitFor();
await shot(admin, 'p6-09-food-cost');

step('customers: segments, the profile with its stamp card and history');
await admin.getByRole('link', { name: 'Customers' }).click();
await admin.getByText(cname).first().click();
await admin.getByText('Stamp card').first().waitFor();
await shot(admin, 'p6-10-customer-profile');
await admin.getByLabel('Close').click();

step('staff: timesheet with the shift, tips, and the drawer over/short');
await admin.getByRole('link', { name: 'Staff & time' }).click();
await admin.getByRole('cell', { name: 'Sophie' }).first().waitFor();
await shot(admin, 'p6-11-timesheets');
await admin.locator('.nav-tabs a', { hasText: 'Schedule' }).click();
await admin.getByText(/Week of/).waitFor();
await admin.locator('.nav-tabs a', { hasText: 'Tips' }).click();
await admin.getByText('Total tips').waitFor();
await admin.locator('.nav-tabs a', { hasText: 'Cash drawers' }).click();
await admin.getByRole('cell', { name: 'Front counter' }).first().waitFor();
await admin.getByText('−$5.00').first().waitFor().catch(async () => admin.getByText('-$5.00').first().waitFor());
await shot(admin, 'p6-12-cash-drawers');
await admin.locator('.nav-tabs a', { hasText: 'Settings' }).click();
await admin.getByText('Staff must be clocked in').waitFor();
await shot(admin, 'p6-13-staff-settings');

await json(await api.put(`${API}/locations/${lid}/staff-settings`, { headers: auth, data: original }), 'staff settings restore');
await browser.close();
if (errors.length) { console.error('Browser errors:\n' + [...new Set(errors)].join('\n')); process.exit(1); }
console.log('Phase 6 walkthrough passed');
