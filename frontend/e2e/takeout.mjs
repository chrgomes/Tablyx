// Walkthrough of the Takeout display (pickup and delivery orders, lanes, split screen, hand-off) against a running stack.
// Usage: node e2e/takeout.mjs [baseUrl] [ownerEmail] [ownerPassword] [screenshotDir]
// Expects the demo data (backend/scripts/seed_demo.py) and online ordering turned on at /order/ember-king-st (run e2e/online.mjs
// once first). Registers its own browsers as a Takeout display and a POS terminal.
import { createRequire } from 'node:module';
const { chromium } = createRequire(import.meta.url)('playwright');

const [base = 'http://localhost:4200', email = 'owner@example.com', password = 'demo-password-123', shots = ''] = process.argv.slice(2);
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

// ---------- set-up through the API ----------
const staff = await browser.newContext();
const api = staff.request;
const login = await json(await api.post(`${API}/auth/login`, { data: { email, password } }), 'login');
const auth = { Authorization: `Bearer ${login.access_token}` };
const lid = (await json(await api.get(`${API}/locations`, { headers: auth }), 'locations'))[0].id;
step('online orders go to the kitchen without a tap on the POS (auto accept), delivery by own drivers');
const sf = await json(await api.get(`${API}/locations/${lid}/storefront`, { headers: auth }), 'storefront');
const body = { ...sf, enabled: true, accept_mode: 'auto', delivery_enabled: true, delivery_provider: 'own',
  delivery_postal_prefixes: sf.delivery_postal_prefixes.length ? sf.delivery_postal_prefixes : ['M5H'],
  hours: Object.fromEntries([...Array(7).keys()].map((d) => [String(d), [['00:00', '24:00']]])) };
for (const k of ['location_id', 'public_url', 'online_payments_ready', 'email_configured', 'sms_configured', 'updated_at']) delete body[k];
await json(await api.put(`${API}/locations/${lid}/storefront`, { headers: auth, data: body }), 'storefront save');
const slug = sf.slug;

// the POS terminal (this context's cookie jar holds its device cookie)
await json(await api.post(`${API}/devices/register`, { headers: auth, data: { name: 'Takeout walkthrough till', location_id: lid, role: 'pos' } }), 'register POS');
const pin = await json(await api.post(`${API}/auth/pin-login`, { data: { pin: '2222' } }), 'pin login');
const pos = { Authorization: `Bearer ${pin.access_token}` };
const menu = await json(await api.get(`${API}/public/stores/${slug}/menu`), 'menu');
const pid = (name) => menu.products.find((p) => p.name === name).id;
async function posOrder(channel, name, items) {
  const o = await json(await api.post(`${API}/orders`, { headers: pos, data: { channel, customer_name: name, items: items.map((n) => ({ product_id: pid(n) })) } }), 'order');
  return json(await api.post(`${API}/orders/${o.id}/send`, { headers: pos, data: { rush: false } }), 'send');
}
const customer = await browser.newContext();
async function online(items, extra = {}) {
  const r = await json(await customer.request.post(`${API}/public/stores/${slug}/checkout`, { data: {
    client_order_id: `walk-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`, payment: 'in_store',
    items: items.map((n) => ({ product_id: pid(n) })), ...extra } }), 'checkout');
  return r.order;
}

// ---------- the takeout screen ----------
step('owner registers a screen as a Takeout display');
const screen = await (await browser.newContext({ viewport: { width: 1600, height: 900 }, deviceScaleFactor: scale })).newPage();
screen.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
screen.on('pageerror', (e) => errors.push(String(e)));
screen.on('dialog', (d) => d.accept());
await screen.goto(`${base}/admin/login`);
await screen.getByLabel('Email').fill(email);
await screen.getByLabel('Password').fill(password);
await screen.getByRole('button', { name: 'Sign in' }).click();
await screen.getByRole('link', { name: 'Devices' }).click();
await screen.getByRole('button', { name: 'Register this device' }).click();
await screen.getByLabel('Name', { exact: true }).fill('Takeout shelf');
await screen.locator('[data-test=role-takeout]').click();
await screen.getByRole('button', { name: 'Register', exact: true }).click();
await screen.getByRole('button', { name: 'Open Takeout display' }).click();
await screen.locator('[data-test=takeout-label]').waitFor();
await screen.evaluate(() => { localStorage.removeItem('kds.takeout.filter'); localStorage.removeItem('kds.takeout.split'); });
await screen.reload();
await screen.getByRole('button', { name: /Tap to start/ }).click();

step('orders come in: counter takeout, online pickup, delivery, a scheduled pickup, and a dine-in order');
const counter = await posOrder('takeout', 'Wes Walk-in', ['Poutine', 'Caesar Salad']);
const dine = await posOrder('dine_in', null, ['Fish & Chips']);
const pickup = await online(['Fish & Chips', 'Butter Tart'], { contact: { name: 'Olivia Online', email: 'olivia@example.com' } });
const delivery = await online(['Poutine', 'Soup of the Day'], { fulfillment: 'delivery',
  contact: { name: 'Dana Delivery', email: 'dana@example.com', phone: '416 555 0144' },
  address: { line1: '100 Queen St W', city: 'Toronto', province: 'ON', postal_code: 'M5H 2N2' } });
const slots = await json(await customer.request.get(`${API}/public/stores/${slug}/slots`), 'slots');
const later = slots.days.flatMap((d) => d.times)[10];
const scheduled = await online(['Caesar Salad'], { scheduled_for: later, contact: { name: 'Sam Scheduled', email: 'sam@example.com' } });

const sel = (n) => `[data-test=takeout-order][data-order-number="${n}"]`;
const card = (n) => screen.locator(sel(n));
for (const o of [counter, pickup, delivery]) await card(o.order_number).first().waitFor();
if (await card(dine.order_number).count()) throw new Error('a dine-in order is on the takeout screen');
await screen.locator('[data-test=takeout-upcoming]', { hasText: `#${scheduled.order_number}` }).waitFor();
const lane = async (n) => (await card(n).first().locator('[data-test=takeout-lane]').innerText()).trim();
if (await lane(counter.order_number) !== 'Counter' || await lane(pickup.order_number) !== 'Online' || await lane(delivery.order_number) !== 'Delivery')
  throw new Error('wrong lanes');
await card(delivery.order_number).first().locator('[data-test=takeout-delivery]', { hasText: 'Own driver' }).waitFor();
await card(delivery.order_number).first().locator('[data-test=takeout-collect]', { hasText: 'Driver collects' }).waitFor();
await card(pickup.order_number).first().locator('[data-test=takeout-due]').waitFor();
await shot(screen, 'to-01-all');

step('one lane at a time: Delivery shows delivery orders only');
await screen.locator('[data-test=lane-delivery]').click();
await card(counter.order_number).waitFor({ state: 'detached' });
await card(pickup.order_number).waitFor({ state: 'detached' });
await card(delivery.order_number).waitFor();
await screen.locator('[data-test=lane-all]').click();

step('split screen: Pickup | Delivery, equal halves; the bump bar controls one lane, X switches');
await screen.locator('[data-test=takeout-split]').click();
const panes = screen.locator('[data-test=takeout-pane]');
await panes.nth(1).waitFor();
if (await panes.count() !== 2) throw new Error('expected two lanes');
const [w0, w1] = await Promise.all([0, 1].map(async (i) => (await panes.nth(i).boundingBox()).width));
if (Math.abs(w0 - w1) > 2) throw new Error(`lanes not even: ${w0} vs ${w1}`);
await panes.nth(0).locator('[data-test=takeout-controlling]').waitFor();
await panes.nth(1).locator(sel(delivery.order_number)).waitFor();
await screen.keyboard.press('KeyX');
await panes.nth(1).locator('[data-test=takeout-controlling]').waitFor();
await shot(screen, 'to-02-split-pickup-delivery');

step('change the split to three lanes: Counter | Online pickup | Delivery');
await screen.locator('[data-test=takeout-split]').click();
await screen.locator('[data-test=pick-pickup]').uncheck();
await screen.locator('[data-test=pick-counter]').check();
await screen.locator('[data-test=pick-online]').check();
await screen.locator('[data-test=takeout-split-save]').click();
await panes.nth(2).waitFor();
await panes.nth(0).locator(sel(counter.order_number)).waitFor();
await panes.nth(1).locator(sel(pickup.order_number)).waitFor();
await shot(screen, 'to-03-split-three');

step('the counter order: finish its stations, then Picked up; undo it from Handed over');
const c = panes.nth(0).locator(sel(counter.order_number));
const doneButtons = c.locator('.station-head button');
for (let n = await doneButtons.count(); n > 0; n = await doneButtons.count()) {
  await doneButtons.first().click();
  for (let i = 0; i < 50 && await doneButtons.count() === n; i++) await screen.waitForTimeout(100);
}
await c.getByText('READY').waitFor();
await c.locator('[data-test=takeout-handover]').click();
await screen.getByText(`#${counter.order_number} picked up`).waitFor();
await c.waitFor({ state: 'detached' });
await screen.locator('[data-test=recall-view]').click();
const handed = screen.locator(sel(counter.order_number));
await handed.waitFor();
await handed.locator('[data-test=takeout-undo]').click();
await screen.getByText(`#${counter.order_number} is back on the takeout screen`).waitFor();
await screen.getByRole('button', { name: 'Open', exact: true }).click();
await card(counter.order_number).first().getByText('READY').waitFor();

step('back to Pickup | Delivery for the final screenshot');
await screen.locator('[data-test=takeout-split]').click();
for (const k of ['counter', 'online']) await screen.locator(`[data-test=pick-${k}]`).uncheck();
await screen.locator('[data-test=pick-pickup]').check();
await screen.locator('[data-test=takeout-split-save]').click();
await panes.nth(2).waitFor({ state: 'detached' });
await panes.nth(0).locator(sel(counter.order_number)).waitFor();  // Pickup holds counter and online orders again
await shot(screen, 'to-04-split-ready');

await browser.close();
const real = errors.filter((e) => !/Failed to load resource: the server responded with a status of (400|401|403|404|409)/.test(e));
if (real.length) { console.error('Console errors:', real); process.exit(1); }
console.log('Takeout walkthrough passed.');
