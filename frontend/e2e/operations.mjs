// Walkthrough of Phase 7b (operations analytics) against a running stack.
// On the POS a server sends two Poutines and a Butter Tart, remakes one Poutine ("Made incorrectly", manager PIN),
// voids the tart with a reason code ("Entered in error", manager PIN), pays, and opens "My shift today". In the back
// office the Kitchen report shows the remake and the reasons, Menu engineering draws its map, Inventory lists the
// remake as waste, Front of house and Labour render, and the employee editor shows start and end dates.
// Usage: node e2e/operations.mjs [baseUrl] [ownerEmail] [ownerPassword] [screenshotDir]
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
const approve = async (p, pin) => {
  await p.getByText('Manager approval').waitFor();
  for (const d of pin) await p.getByRole('dialog').getByRole('button', { name: d, exact: true }).click();
  await p.getByRole('dialog').getByRole('button', { name: 'Enter' }).click();
};

// ---------- set-up ----------
const till = await browser.newContext({ viewport: { width: 1280, height: 860 }, deviceScaleFactor: scale });
const api = till.request;
const login = await json(await api.post(`${API}/auth/login`, { data: { email, password } }), 'login');
const auth = { Authorization: `Bearer ${login.access_token}` };
const lid = (await json(await api.get(`${API}/locations`, { headers: auth }), 'locations'))[0].id;
const staff = await json(await api.get(`${API}/locations/${lid}/staff-settings`, { headers: auth }), 'staff settings');
const { location_id: _l, ...staffSettings } = staff;
await json(await api.put(`${API}/locations/${lid}/staff-settings`, { headers: auth, data: { ...staffSettings, require_clock_in: false, require_cash_drawer: false } }), 'staff settings');
await json(await api.post(`${API}/devices/register`, { headers: auth, data: { name: 'Operations walkthrough till', location_id: lid, role: 'pos' } }), 'register POS');
const q = { location_id: lid, period: 'today', compare: 'none' };
const kitchenBefore = await json(await api.get(`${API}/analytics/kitchen`, { headers: auth, params: q }), 'kitchen before');
const kcard = (d, key) => d.totals.find((c) => c.key === key);

// ---------- POS ----------
const pos = watch(await till.newPage());
await pos.goto(`${base}/pos`);
await pos.getByText('Enter your PIN').waitFor();
for (const d of '2222') await pos.getByRole('button', { name: d, exact: true }).click();
await pos.getByRole('button', { name: 'Enter' }).click();

step('takeout: two Poutines and a Butter Tart, sent to the kitchen');
await pos.locator('a', { hasText: 'Takeout' }).click();
await pos.getByRole('button', { name: /Poutine/ }).first().click();
await pos.getByRole('button', { name: /Poutine/ }).first().click();
await pos.getByRole('button', { name: /Butter Tart/ }).first().click();
await pos.locator('[data-test=send]').click();
await pos.getByText('Sent to kitchen').waitFor();

step('remake one Poutine: "Made incorrectly", with the manager PIN; the bill stays the same');
const total = async () => (await pos.locator('[data-test=pay]').innerText()).trim();
const before = await total();
await pos.locator('button.line', { hasText: 'Poutine' }).first().click();
await pos.getByText('Remake (make it again').waitFor();
await shot(pos, 'p7b-01-void-or-remake');
await pos.locator('[data-remake=made_incorrectly]').click();
await approve(pos, '1111');
await pos.getByText('sent to the kitchen again as a rush').waitFor();
if ((await total()) !== before) throw new Error(`the bill changed after a remake: ${before} → ${await total()}`);

step('void the Butter Tart: "Entered in error", with the manager PIN');
await pos.locator('button.line', { hasText: 'Butter Tart' }).first().click();
await pos.locator('[data-void=wrong_item_entered]').click();
await approve(pos, '1111');
await pos.locator('button.line.voided', { hasText: 'Butter Tart' }).waitFor();
await pos.getByText('Void · Entered in error').waitFor();

step('pay cash');
await pos.locator('[data-test=pay]').click();
const dlg = pos.getByRole('dialog');
await dlg.getByRole('button', { name: 'Pay in full' }).click();
await dlg.getByRole('button', { name: 'No tip' }).click();
await dlg.getByRole('button', { name: /Cash/ }).click();
await dlg.getByRole('button', { name: 'Take cash' }).click();
await dlg.getByText('Paid', { exact: true }).waitFor();
await dlg.getByRole('button', { name: /Done|Close/ }).first().click();

step('My shift today: the server\'s own figures');
await pos.locator('[data-test=clock-button]').click();
await pos.locator('[data-test=my-shift]').click();
await pos.locator('[data-test=my-shift-figures]').waitFor();
const server = await json(await api.post(`${API}/auth/pin-login`, { data: { pin: '2222' } }), 'pin login');
const mine = await json(await api.get(`${API}/analytics/my-shift`, { headers: { Authorization: `Bearer ${server.access_token}` } }), 'my shift');
const shown = (await pos.locator('[data-test=my-net]').innerText()).trim();
const expect = (mine.net_sales_cents / 100).toLocaleString('en-CA', { style: 'currency', currency: 'CAD' });
if (shown !== expect) throw new Error(`My shift shows ${shown}, the API says ${expect}`);
if (mine.remakes < 1) throw new Error('my shift does not count the remake');
await shot(pos, 'p7b-02-my-shift');
const refused = await api.get(`${API}/analytics/kitchen`, { headers: { Authorization: `Bearer ${server.access_token}` }, params: q });
if (refused.status() !== 403) throw new Error(`a server should not see the kitchen report (got ${refused.status()})`);

// ---------- back office ----------
const kitchen = await json(await api.get(`${API}/analytics/kitchen`, { headers: auth, params: q }), 'kitchen after');
if (kcard(kitchen, 'remakes').value !== kcard(kitchenBefore, 'remakes').value + 1) throw new Error('remakes did not go up by 1');
const ctx = await browser.newContext({ viewport: { width: 1400, height: 950 }, deviceScaleFactor: scale });
const admin = watch(await ctx.newPage());
await admin.goto(`${base}/admin/login`);
await admin.getByLabel('Email').fill(email);
await admin.getByLabel('Password').fill(password);
await admin.getByRole('button', { name: 'Sign in' }).click();
await admin.getByRole('heading', { name: 'Today' }).waitFor();

step('Reports → Kitchen: order accuracy, remakes and the reasons');
await admin.goto(`${base}/admin/reports?tab=kitchen&period=today&compare=none`);
await admin.locator('[data-kpi=order_accuracy]').waitFor();
const acc = (await admin.locator('[data-kpi=order_accuracy] .fs-4').innerText()).trim();
if (acc !== `${kcard(kitchen, 'order_accuracy').value.toFixed(1)}%`) throw new Error(`order accuracy shows ${acc}`);
await admin.locator('[data-table=reasons]').getByRole('cell', { name: 'Made incorrectly' }).waitFor();
await admin.locator('[data-table=reasons]').getByRole('cell', { name: 'Wrong item entered' }).waitFor();
await admin.locator('[data-table=remakes]').getByRole('cell', { name: 'Poutine' }).first().waitFor();
await shot(admin, 'p7b-03-kitchen');

step('Menu engineering: the quadrant map and the table');
await admin.locator('[data-tab=menu]').click();
await admin.locator('[data-table=engineering]').waitFor();
await admin.locator('canvas').first().waitFor();
await admin.locator('[data-figure=recipe_coverage]').waitFor();
await shot(admin, 'p7b-04-menu-engineering');

step('Inventory: the remade Poutine is waste');
await admin.locator('[data-tab=inventory]').click();
await admin.locator('[data-table=waste]').getByRole('cell', { name: 'Remake' }).waitFor();
await shot(admin, 'p7b-05-inventory');

step('Front of house and Labour render');
await admin.locator('[data-tab=foh]').click();
await admin.locator('[data-figure=table_turns]').waitFor();
await shot(admin, 'p7b-06-front-of-house');
await admin.locator('[data-tab=labour]').click();
await admin.locator('[data-figure=turnover]').waitFor();
await admin.locator('[data-table=employees]').waitFor();
await shot(admin, 'p7b-07-labour');

step('the CSV export of the Kitchen report has its tables');
const csv = await api.get(`${API}/analytics/export`, { headers: auth, params: { ...q, report: 'kitchen', format: 'csv' } });
if (!csv.ok() || !(await csv.text()).includes('Void and remake reasons')) throw new Error('kitchen CSV is missing its tables');

step('Employees: start and end dates');
await admin.getByRole('link', { name: 'Employees' }).click();
await admin.locator('tr[role=button]', { hasText: 'Sophie' }).first().click();
await admin.getByLabel('Start date').waitFor();
await admin.getByLabel('End date').waitFor();
await shot(admin, 'p7b-08-employee-dates');

await json(await api.put(`${API}/locations/${lid}/staff-settings`, { headers: auth, data: staffSettings }), 'restore staff settings');
await browser.close();
if (errors.length) { console.error('Browser errors:\n' + errors.join('\n')); process.exit(1); }
console.log('OK: Phase 7b walkthrough passed');
