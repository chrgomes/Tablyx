// Walkthrough of café features against a running stack: cup labels (a label printer prints a sticker per cup) and
// meal deals (a deal billed as one line whose items reach the kitchen and cup labels separately).
// Usage: node e2e/cafe.mjs [baseUrl] [screenshotDir]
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


// ---------- a café: drinks and a label printer ----------
step('a café signs up (quick service) with a latte and a label printer');
const email = `cafe-${Date.now()}@example.com`;
const password = 'walkthrough-pass-1';
const ownerCtx = await browser.newContext({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: scale });
const api = ownerCtx.request;
const reg = await json(await api.post(`${API}/auth/register`, { data: { company_name: 'Corner Café Ltd.', restaurant_name: 'Corner Café',
  owner_first_name: 'Rae', email, password, location_name: 'Main St', province: 'ON', business_type: 'quick_service' } }), 'register');
const auth = { Authorization: `Bearer ${reg.access_token}` };
const loc = (await json(await api.get(`${API}/locations`, { headers: auth }), 'locations'))[0];
const rid = (await json(await api.get(`${API}/restaurants`, { headers: auth }), 'restaurants'))[0].id;
const cats = await json(await api.get(`${API}/tax-categories`, { headers: auth }), 'tax categories');
const food = cats.find((c) => c.code === 'food').id;
const product = async (name, cents) => json(await api.post(`${API}/products`, { headers: auth, data: {
  restaurant_id: rid, tax_category_id: food, name, base_price_cents: cents, is_quick_access: true } }), name);
const latte = await product('Latte', 525);
const m = await json(await api.post(`${API}/menus`, { headers: auth, data: { restaurant_id: rid, name: 'Café', location_ids: [loc.id] } }), 'menu');
await json(await api.post(`${API}/menus/${m.id}/categories`, { headers: auth, data: { name: 'Drinks', product_ids: [latte.id] } }), 'category');
const setup = await json(await api.post(`${API}/kitchen-printers`, { headers: auth, data: {
  location_id: loc.id, name: 'Cup labels', protocol: 'star_cloudprnt', paper_width_mm: 58 } }), 'label printer');
const sf = await json(await api.get(`${API}/locations/${loc.id}/storefront`, { headers: auth }), 'storefront');
const body = { ...sf, enabled: true, slug: `corner-cafe-${Date.now() % 100000}`, accept_mode: 'auto', pay_in_store: true, pay_online: false };
for (const k of ['location_id', 'public_url', 'online_payments_ready', 'email_configured', 'sms_configured', 'updated_at']) delete body[k];
const slug = (await json(await api.put(`${API}/locations/${loc.id}/storefront`, { headers: auth, data: body }), 'storefront on')).slug;

const admin = await ownerCtx.newPage();
watch(admin, 'admin');
await admin.goto(`${base}/admin`);
await admin.waitForLoadState('networkidle');
if (admin.url().includes('/login')) {
  await admin.getByLabel('Email').fill(email);
  await admin.getByLabel('Password').fill(password);
  await admin.getByRole('button', { name: /Sign in/ }).click();
  await admin.waitForURL((u) => u.pathname.startsWith('/admin') && !u.pathname.includes('login'));
}

// ---------- cup labels ----------
step('Kitchen & printers: the bar station prints cup labels');
await admin.getByRole('link', { name: 'Kitchen & printers' }).click();
await admin.waitForURL(/\/admin\/kitchen$/);
await admin.locator('tbody tr', { hasText: 'Kitchen' }).getByRole('button', { name: 'Edit' }).click();
await admin.locator('[data-test=station-labels]').selectOption({ label: 'Cup labels' });
await shot(admin, 'cafe-01-station-labels');
await admin.getByRole('button', { name: 'Save' }).click();
await admin.locator('[data-test="labels-Kitchen"]').getByText('Cup labels').waitFor();
await admin.locator('[data-test=tab-printers]').click();
await admin.getByText('Stations: Kitchen (cup labels)').waitFor();

step('a customer orders two lattes, one sticker per cup');
const menu = await json(await api.get(`${API}/public/stores/${slug}/menu`), 'public menu');
const cust = await browser.newContext();
const order = (await json(await cust.request.post(`${API}/public/stores/${slug}/checkout`, { data: {
  client_order_id: `cafe-${Date.now()}`, payment: 'in_store', contact: { name: 'Ana', email: 'ana@example.com' },
  items: [{ product_id: menu.products.find((p) => p.name === 'Latte').id, quantity: 2, notes: 'oat milk' }] } }), 'checkout')).order;
await admin.reload();
await admin.locator('[data-test=tab-printers]').click();
await admin.locator('tbody tr', { hasText: 'Cup labels' }).getByRole('button', { name: 'Jobs' }).click();
await admin.locator('app-modal tbody tr td:nth-child(2)', { hasText: 'label' }).nth(1).waitFor({ timeout: 10000 });
const kinds = await admin.locator('app-modal tbody tr td:nth-child(2)').allTextContents();
if (kinds.filter((k) => k.trim() === 'label').length !== 2) throw new Error(`two label jobs expected, got ${kinds}`);
await shot(admin, 'cafe-02-label-jobs');

step('the label printer collects them (Star CloudPRNT)');
const basic = { Authorization: `Basic ${Buffer.from(`${setup.username}:${setup.password}`).toString('base64')}` };
const printer = await browser.newContext();
const labels = [];
for (let i = 0; i < 2; i++) {
  const poll = await json(await printer.request.post(`${API}/print/star`, { headers: basic, data: { statusCode: '200%20OK' } }), 'poll');
  if (!poll.jobReady) throw new Error('a label should be waiting');
  labels.push(await (await printer.request.get(`${API}/print/star?token=${poll.jobToken}`, { headers: basic })).text());
  await printer.request.delete(`${API}/print/star?code=200%20OK&token=${poll.jobToken}`, { headers: basic });
}
for (const [i, l] of labels.entries()) {
  if (!l.includes(`#${order.order_number}`) || !/Ana/i.test(l) || !/LATTE/i.test(l) || !l.includes('oat milk')) throw new Error(`label: ${l}`);
  if (!l.includes(`${i + 1} of 2`) && !l.includes(`${2 - i} of 2`)) throw new Error(`label count: ${l}`);
}
console.log(labels[0]);

// ---------- meal deals ----------
step('Modifiers: a "Pick a drink" group whose choice makes a latte');
const muffin = await product('Muffin', 350);
const counter = await json(await api.post(`${API}/kitchen-stations`, { headers: auth, data: { location_id: loc.id, name: 'Counter' } }), 'counter');
await json(await api.put(`${API}/locations/${loc.id}/kitchen-routes`, { headers: auth, data: { routes: [
  { product_id: muffin.id, station_id: counter.id }] } }), 'pastries to the counter');  // no label printer there
await admin.goto(`${base}/admin/modifiers`);
await admin.getByRole('button', { name: 'New group' }).click();
await admin.locator('#g1').fill('Pick a drink');
await admin.locator('#g3').fill('1');
await admin.locator('[data-test=mod-name-0]').fill('Latte');
await admin.locator('[data-test=makes-0]').selectOption({ label: 'Latte' });
await shot(admin, 'cafe-03-deal-group');
await admin.getByRole('button', { name: 'Save' }).click();
await admin.getByText('makes Latte').waitFor();
const groups = await json(await api.get(`${API}/modifier-groups?restaurant_id=${rid}`, { headers: auth }), 'groups');
const drinkGroup = groups.find((g) => g.name === 'Pick a drink');
const milk = await json(await api.post(`${API}/modifier-groups`, { headers: auth, data: { restaurant_id: rid, name: 'Milk',
  min_select: 0, modifiers: [{ name: 'Oat milk', price_delta_cents: 50 }] } }), 'milk group');
const pastry = await json(await api.post(`${API}/modifier-groups`, { headers: auth, data: { restaurant_id: rid, name: 'Pick a pastry',
  min_select: 1, modifiers: [{ name: 'Muffin', product_id: muffin.id }] } }), 'pastry group');
const deal = await json(await api.post(`${API}/products`, { headers: auth, data: { restaurant_id: rid, tax_category_id: food,
  name: 'Coffee & muffin', base_price_cents: 750, modifier_group_ids: [drinkGroup.id, milk.id, pastry.id] } }), 'deal');
await json(await api.post(`${API}/menus/${m.id}/categories`, { headers: auth, data: { name: 'Deals', product_ids: [deal.id] } }), 'deals category');

step('a customer orders the deal: one line on the bill, a cup label for the latte');
const menu2 = await json(await api.get(`${API}/public/stores/${slug}/menu`), 'public menu');
const dealOut = menu2.products.find((p) => p.name === 'Coffee & muffin');
if (!dealOut) throw new Error('the deal should be on the menu');
const mod = (g, n) => g.modifiers.find((x) => x.name === n).id;
const dealOrder = (await json(await cust.request.post(`${API}/public/stores/${slug}/checkout`, { data: {
  client_order_id: `cafe-deal-${Date.now()}`, payment: 'in_store', contact: { name: 'Jo', email: 'jo@example.com' },
  items: [{ product_id: deal.id, quantity: 1, modifiers: [{ modifier_id: mod(drinkGroup, 'Latte') }, { modifier_id: mod(milk, 'Oat milk') },
    { modifier_id: mod(pastry, 'Muffin') }] }] } }), 'deal checkout')).order;
const lines = dealOrder.items ?? [];
if (lines.length && (lines.length !== 1 || lines[0].line_total_cents !== 800)) throw new Error(`one $8.00 line expected: ${JSON.stringify(lines)}`);
const poll = await json(await printer.request.post(`${API}/print/star`, { headers: basic, data: { statusCode: '200%20OK' } }), 'poll');
if (!poll.jobReady) throw new Error('the latte in the deal should print a cup label');
const dealLabel = await (await printer.request.get(`${API}/print/star?token=${poll.jobToken}`, { headers: basic })).text();
await printer.request.delete(`${API}/print/star?code=200%20OK&token=${poll.jobToken}`, { headers: basic });
if (!/LATTE/.test(dealLabel) || !dealLabel.includes('Oat milk') || !dealLabel.includes('(Coffee & muffin)') || !dealLabel.includes('1 of 1')) {
  throw new Error(`deal label: ${dealLabel}`);
}
console.log(dealLabel);
const after = await json(await printer.request.post(`${API}/print/star`, { headers: basic, data: { statusCode: '200%20OK' } }), 'poll');
if (after.jobReady) throw new Error('the muffin should not print a cup label');

if (errors.length) throw new Error(`console errors:\n${errors.join('\n')}`);
await browser.close();
console.log('café walkthrough passed');
