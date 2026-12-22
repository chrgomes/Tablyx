// Walkthrough of quick service (part 1) against a running stack: sign up as a food truck, the location's counter
// settings, then a counter sale on the POS: no floor plan, here or to go, the optional name prompt, cash, and the
// order going to the kitchen once paid.
// Usage: node e2e/quickservice.mjs [baseUrl] [screenshotDir]
// Needs open sign-up on the server (POS_SIGNUP_MODE=open). Creates its own account each run.
import { createRequire } from 'node:module';
const { chromium } = createRequire(import.meta.url)('playwright');

const [base = 'http://localhost:4200', shots = ''] = process.argv.slice(2);
const scale = Number(process.env.SHOT_SCALE ?? 1);
const API = `${base}/api/v1`;
const browser = await chromium.launch();
const errors = [];
const step = (s) => console.log('•', s);
const shot = async (p, name) => { if (!shots) return; await p.waitForTimeout(400); await p.screenshot({ path: `${shots}/${name}.png` }); };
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
const watch = (p, who) => {
  p.on('pageerror', (e) => errors.push(`${who}: ${e.message}`));
  p.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) errors.push(`${who}: ${m.text()}`); });
};

// ---------- sign up as a food truck ----------
const email = `truck-${Date.now()}@example.com`;
const password = 'walkthrough-pass-1';
const ownerCtx = await browser.newContext({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: scale });
const admin = await ownerCtx.newPage();
watch(admin, 'admin');
step('sign-up asks what kind of business; a food truck is chosen');
await admin.goto(`${base}/admin/register`);
await admin.getByTestId('business-types').waitFor();
await admin.locator('label[for=bt-food_truck]').click();
await admin.getByLabel('Company name').fill('Rolling Dogs Inc.');
await admin.getByLabel('Business name').fill('Rolling Dogs');
await admin.getByLabel('Location name').fill('Truck 1');
await admin.getByLabel('First name').fill('Tess');
await admin.getByLabel('Email').fill(email);
await admin.getByLabel('Password').fill(password);
await shot(admin, 'qs-01-signup');
await admin.getByRole('button', { name: 'Create account' }).click();
await admin.waitForURL((u) => u.pathname.startsWith('/admin') && !u.pathname.includes('register'));

const api = ownerCtx.request;
const login = await json(await api.post(`${API}/auth/login`, { data: { email, password } }), 'login');
const auth = { Authorization: `Bearer ${login.access_token}` };
const loc = (await json(await api.get(`${API}/locations`, { headers: auth }), 'locations'))[0];
if (loc.business_type !== 'food_truck' || !loc.counter_mode || !loc.fire_after_payment || loc.show_floor) {
  throw new Error(`food truck defaults not applied: ${JSON.stringify(loc)}`);
}

step('the location settings show the type and its counter settings');
await admin.goto(`${base}/admin/locations`);
await admin.getByTestId('loc-type').getByText('Food truck').waitFor();
await admin.getByRole('button', { name: 'Edit', exact: true }).first().click();
await admin.getByTestId('service-settings').waitFor();
if (!(await admin.getByLabel(/Counter service/).isChecked())) throw new Error('counter service should be on');
if (await admin.getByLabel(/Tables and floor plan/).isChecked()) throw new Error('floor plan should be off');
await shot(admin, 'qs-02-location-settings');
await admin.getByRole('button', { name: 'Cancel' }).click();

step('menu and a cashier, set up through the API');
const rid = (await json(await api.get(`${API}/restaurants`, { headers: auth }), 'restaurants'))[0].id;
const cats = await json(await api.get(`${API}/tax-categories`, { headers: auth }), 'tax categories');
const food = cats.find((c) => c.code === 'food').id;
const product = async (name, cents) => json(await api.post(`${API}/products`, { headers: auth, data: {
  restaurant_id: rid, tax_category_id: food, name, base_price_cents: cents, is_quick_access: true } }), name);
const dog = await product('Hot dog', 600);
const fries = await product('Fries', 450);
const menu = await json(await api.post(`${API}/menus`, { headers: auth, data: { restaurant_id: rid, name: 'Truck', location_ids: [loc.id] } }), 'menu');
await json(await api.post(`${API}/menus/${menu.id}/categories`, { headers: auth, data: { name: 'Food', product_ids: [dog.id, fries.id] } }), 'category');
const roles = await json(await api.get(`${API}/roles`, { headers: auth }), 'roles');
await json(await api.post(`${API}/employees`, { headers: auth, data: { first_name: 'Cam', role_id: roles.find((r) => r.name === 'Server').id,
  pin: '4242', location_ids: [loc.id] } }), 'cashier');

// ---------- the POS ----------
const posCtx = await browser.newContext({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: scale });
await json(await posCtx.request.post(`${API}/devices/register`, { headers: auth, data: { name: 'Truck till', location_id: loc.id, role: 'pos' } }), 'register POS');
const pos = await posCtx.newPage();
watch(pos, 'pos');
step('the cashier unlocks the POS and it opens on a new counter order, with no floor plan');
await pos.goto(`${base}/pos`);
await pos.getByText('Enter your PIN').waitFor();
for (const d of '4242') await pos.getByRole('button', { name: d, exact: true }).click();
await pos.getByRole('button', { name: 'Enter' }).click();
await pos.waitForURL(/\/pos\/new/);
await pos.locator('[data-test=nav-new-order]').waitFor();
if (await pos.locator('[data-test=nav-floor]').count()) throw new Error('the Floor button should be hidden');
await pos.getByText('Counter', { exact: true }).first().waitFor();

step('two hot dogs and fries, to go');
await pos.locator('[data-test=dine-to-go]').click();
await pos.getByRole('button', { name: /Hot dog/ }).first().click();
await pos.waitForURL(/\/pos\/order\//);
await pos.getByRole('button', { name: /Hot dog/ }).first().click();
await pos.getByRole('button', { name: /Fries/ }).first().click();
await pos.getByText('Fries').last().waitFor();
if ((await pos.locator('[data-test=dine-to-go]').getAttribute('aria-pressed')) !== 'true') throw new Error('to go should stay selected');
await shot(pos, 'qs-03-counter-order');

step('Pay asks for an optional name, then takes cash; the order goes to the kitchen once paid');
await pos.locator('[data-test=pay]').click();
await pos.getByText('Name for the order?').waitFor();
await pos.locator('[data-test=name-input]').fill('Lee');
await shot(pos, 'qs-04-name-prompt');
await pos.locator('[data-test=name-continue]').click();
const dlg = pos.getByRole('dialog');
await dlg.locator('[data-test=balance]').getByText('$18.65').waitFor();  // 16.50 + 13% HST
await dlg.getByRole('button', { name: 'Pay in full' }).click();
await dlg.getByRole('button', { name: 'No tip' }).click();  // tips are on by default
await dlg.getByRole('button', { name: /Cash/ }).click();
await dlg.getByRole('button', { name: 'Take cash' }).click();
await dlg.getByText('Paid', { exact: true }).waitFor();
await shot(pos, 'qs-05-paid');
await dlg.getByRole('button', { name: 'Done' }).click();
await pos.getByText(/Order #\d+ paid · sent to the kitchen/).waitFor();
await pos.waitForURL(/\/pos\/new/);
await shot(pos, 'qs-06-next-customer');

step('the kitchen ticket is marked to go, with the name');
const pin = await json(await posCtx.request.post(`${API}/auth/pin-login`, { data: { pin: '4242' } }), 'pin login');
const pauth = { Authorization: `Bearer ${pin.access_token}` };
const orders = await json(await posCtx.request.get(`${API}/orders`, { headers: pauth }), 'orders');
const list = orders.items ?? orders;
const sold = list.find((o) => o.customer_name === 'Lee');
if (!sold || sold.status !== 'closed') throw new Error(`order not closed: ${JSON.stringify(sold)}`);
const tickets = await json(await posCtx.request.get(`${API}/orders/${sold.id}/tickets`, { headers: pauth }), 'tickets');
if (tickets.length !== 1 || tickets[0].dine_option !== 'to_go' || tickets[0].customer_name !== 'Lee') {
  throw new Error(`unexpected tickets: ${JSON.stringify(tickets)}`);
}

step('the receipt shows the order number, to go and the name');
await pos.goto(`${base}/pos/receipt/${sold.id}`);
await pos.getByText('Enter your PIN').waitFor();  // a reload locks the terminal
for (const d of '4242') await pos.getByRole('button', { name: d, exact: true }).click();
await pos.getByRole('button', { name: 'Enter' }).click();
await pos.getByText(new RegExp(`Order #${sold.order_number} · To go · Lee`)).waitFor();
await shot(pos, 'qs-07-receipt');

await browser.close();
if (errors.length) { console.error('Console errors:\n' + errors.join('\n')); process.exit(1); }
console.log('quick service walkthrough passed');
