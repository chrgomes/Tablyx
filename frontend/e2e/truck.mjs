// Walkthrough of truck stops (quick service part 2) against a running stack: a food truck plans a stop in the back
// office, the ordering page is closed until a stop starts, the POS starts a stop with an event menu, a customer orders
// for pickup at the stop's address, the POS ends the stop and ordering closes, and Reports splits sales by stop.
// Usage: node e2e/truck.mjs [baseUrl] [screenshotDir]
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

// ---------- a food truck with a menu, an event menu, a cashier and online ordering ----------
step('a food truck signs up; truck stops are on by default');
const email = `stops-${Date.now()}@example.com`;
const password = 'walkthrough-pass-1';
const ownerCtx = await browser.newContext({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: scale });
const api = ownerCtx.request;
const reg = await json(await api.post(`${API}/auth/register`, { data: { company_name: 'Rolling Dogs Inc.', restaurant_name: 'Rolling Dogs',
  owner_first_name: 'Tess', email, password, location_name: 'Truck 1', province: 'ON', business_type: 'food_truck' } }), 'register');
const auth = { Authorization: `Bearer ${reg.access_token}` };
const loc = (await json(await api.get(`${API}/locations`, { headers: auth }), 'locations'))[0];
if (!loc.truck_stops) throw new Error('truck stops should be on for a food truck');
const rid = (await json(await api.get(`${API}/restaurants`, { headers: auth }), 'restaurants'))[0].id;
const cats = await json(await api.get(`${API}/tax-categories`, { headers: auth }), 'tax categories');
const food = cats.find((c) => c.code === 'food').id;
const product = async (name, cents) => json(await api.post(`${API}/products`, { headers: auth, data: {
  restaurant_id: rid, tax_category_id: food, name, base_price_cents: cents, is_quick_access: true } }), name);
const dog = await product('Hot dog', 600);
const fries = await product('Fries', 450);
const festDog = await product('Festival dog', 900);
const menu = async (name, items) => {
  const m = await json(await api.post(`${API}/menus`, { headers: auth, data: { restaurant_id: rid, name, location_ids: [loc.id] } }), name);
  await json(await api.post(`${API}/menus/${m.id}/categories`, { headers: auth, data: { name: 'Food', product_ids: items } }), `${name} category`);
  return m;
};
await menu('Everyday', [dog.id, fries.id]);
const fest = await menu('Festival', [festDog.id, fries.id]);
const roles = await json(await api.get(`${API}/roles`, { headers: auth }), 'roles');
const cam = await json(await api.post(`${API}/employees`, { headers: auth, data: { first_name: 'Cam', role_id: roles.find((r) => r.name === 'Server').id,
  pin: '4242', location_ids: [loc.id], hourly_rate_cents: 2400 } }), 'cashier');
const sf = await json(await api.get(`${API}/locations/${loc.id}/storefront`, { headers: auth }), 'storefront');
const body = { ...sf, enabled: true, slug: `rolling-dogs-${Date.now() % 100000}`, accept_mode: 'auto', pay_in_store: true, pay_online: false };
for (const k of ['location_id', 'public_url', 'online_payments_ready', 'email_configured', 'sms_configured', 'updated_at']) delete body[k];
const store = await json(await api.put(`${API}/locations/${loc.id}/storefront`, { headers: auth, data: body }), 'storefront on');
const slug = store.slug;

const rows0 = (st) => [...(st.current_stop ? [st.current_stop] : []), ...(st.upcoming_stops ?? [])];

// ---------- back office: the schedule ----------
const admin = await ownerCtx.newPage();
watch(admin, 'admin');
await admin.goto(`${base}/admin`);
await admin.waitForLoadState('networkidle');
if (admin.url().includes('/login')) {  // the sign-up already left a session in this browser on most setups
  await admin.getByLabel('Email').fill(email);
  await admin.getByLabel('Password').fill(password);
  await admin.getByRole('button', { name: /Sign in/ }).click();
  await admin.waitForURL((u) => u.pathname.startsWith('/admin') && !u.pathname.includes('login'));
}

step('the location settings have Truck stops switched on');
await admin.goto(`${base}/admin/locations`);
await admin.getByRole('button', { name: 'Edit', exact: true }).first().click();
if (!(await admin.locator('[data-test=truck-stops]').isChecked())) throw new Error('Truck stops should be on');
await admin.getByRole('button', { name: 'Cancel' }).click();

step('Stops: plan tomorrow at the farmers market');
await admin.getByRole('link', { name: 'Stops' }).click();
await admin.waitForURL(/\/admin\/stops/);
await admin.getByText('No stops planned').waitFor();
await admin.locator('[data-test=add-stop]').click();
await admin.locator('[data-test=stop-place]').fill('Farmers market');
await admin.locator('[data-test=stop-address]').fill('100 Market St, Toronto');
const tomorrow = new Date(Date.now() + 86400000).toLocaleDateString('en-CA', { timeZone: 'America/Toronto' });
await admin.locator('[data-test=stop-date]').fill(tomorrow);
await admin.locator('[data-test=stop-start]').fill('11:00');
await admin.locator('[data-test=stop-end]').fill('15:00');
await admin.locator('[data-test=stop-add-price]').selectOption({ label: 'Fries ($4.50)' });  // market price for fries
await admin.locator('[data-test="stop-price-Fries"]').fill('5.5');
await shot(admin, 'ts-01-plan-stop');
await admin.locator('[data-test=stop-save]').click();
await admin.locator('[data-test=upcoming]').getByText('Farmers market').waitFor();
await admin.locator('[data-test=upcoming]').getByText('1 stop price').waitFor();
await shot(admin, 'ts-02-schedule');

// ---------- the ordering page with no stop ----------
const custCtx = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: scale, isMobile: true });
const cust = await custCtx.newPage();
watch(cust, 'customer');
step('the ordering page: not parked anywhere, and the next stop is listed');
await cust.goto(`${base}/order/${slug}`);
await cust.locator('[data-test=find-us]').getByText("We're not parked anywhere right now.").waitFor();
await cust.locator('[data-test=upcoming-stops]').getByText('Farmers market').waitFor();
await cust.getByText('Closed · order for our next stop').waitFor();
await shot(cust, 'ts-03-portal-no-stop');

// ---------- the POS starts a stop with the event menu ----------
const posCtx = await browser.newContext({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: scale });
await json(await posCtx.request.post(`${API}/devices/register`, { headers: auth, data: { name: 'Truck till', location_id: loc.id, role: 'pos' } }), 'register POS');
const pos = await posCtx.newPage();
watch(pos, 'pos');
step('the cashier signs in; the header shows No stop');
await pos.goto(`${base}/pos`);
await pos.getByText('Enter your PIN').waitFor();
for (const d of '4242') await pos.getByRole('button', { name: d, exact: true }).click();
await pos.getByRole('button', { name: 'Enter' }).click();
await pos.waitForURL(/\/pos\/new/);
await pos.locator('[data-test=stop-button]', { hasText: 'No stop' }).waitFor();
await pos.getByRole('button', { name: /Hot dog/ }).first().waitFor();

step('"We\'re at Ontario Place until 8": start a stop with the Festival menu');
await pos.locator('[data-test=stop-button]').click();
const dlg = pos.getByRole('dialog');
await dlg.getByText('Farmers market').waitFor();  // the planned stop can be started early instead
await dlg.locator('[data-test=stop-place]').fill('Ontario Place');
await dlg.locator('[data-test=stop-address]').fill('955 Lake Shore Blvd W, Toronto');
const until = new Date(Date.now() + 3 * 3600_000);
await dlg.locator('[data-test=stop-until]').fill(`${String(until.getHours()).padStart(2, '0')}:${String(until.getMinutes()).padStart(2, '0')}`);
await dlg.getByLabel('Menu').selectOption({ label: 'Festival' });
await shot(pos, 'ts-04-pos-start-stop');
await dlg.locator('[data-test=stop-start]').click();
await pos.locator('[data-test=stop-button]', { hasText: 'Ontario Place' }).waitFor();
await pos.getByRole('button', { name: /Hot dog/ }).first().waitFor({ state: 'detached' });  // the event menu replaced the usual ones
await pos.getByRole('button', { name: /Festival dog/ }).first().waitFor();
await shot(pos, 'ts-05-pos-at-stop');

// ---------- a customer orders for pickup at the stop ----------
step('the ordering page: find us at Ontario Place, with the Festival menu');
await cust.reload();
await cust.locator('[data-test=current-stop]', { hasText: 'Ontario Place' }).waitFor();
await cust.getByText('Open now').waitFor();
await cust.locator('[data-test="product-Festival dog"]').click();
await cust.locator('[data-test=cart-line]').first().waitFor({ state: 'attached' });
if (await cust.locator('[data-test="product-Hot dog"]').count()) throw new Error('the online menu should follow the stop');
await shot(cust, 'ts-06-portal-at-stop');

step('checkout says where to pick up; the tracking page shows the stop address');
await cust.goto(`${base}/order/${slug}/checkout`);
await cust.locator('[data-test=co-stop]').getByText('955 Lake Shore Blvd W, Toronto', { exact: false }).waitFor();
await cust.locator('[data-test=co-name]').fill('Casey Customer');
await cust.locator('[data-test=co-email]').fill('casey@example.com');
await cust.locator('[data-test=pay-in-store]').check();
await shot(cust, 'ts-07-portal-checkout');
await cust.locator('[data-test=place-order]').click();
await cust.locator('[data-test=track-pickup]').getByText('Ontario Place, 955 Lake Shore Blvd W, Toronto', { exact: false }).waitFor();
await shot(cust, 'ts-08-portal-tracking');

step('ordering ahead for tomorrow\'s market: its menu, its price for fries, and its pickup times');
await cust.goto(`${base}/order/${slug}`);
const marketOpt = await cust.locator('[data-test=order-for] option', { hasText: 'Farmers market' }).getAttribute('value');
await cust.locator('[data-test=order-for]').selectOption(marketOpt);
await cust.locator('[data-test="product-Hot dog"]').first().waitFor();  // the market uses the usual menus
await cust.locator('[data-test="product-Fries"]').first().getByText('$5.50').waitFor();
await cust.locator('[data-test="product-Fries"]').first().click();
await cust.locator('[data-test=cart-line]').first().waitFor({ state: 'attached' });
await shot(cust, 'ts-08b-portal-order-ahead');
await cust.goto(`${base}/order/${slug}/checkout`);
await cust.locator('[data-test=co-stop]').getByText('Farmers market').waitFor();
const opts = await cust.locator('[data-test=when] option').evaluateAll((os) => os.map((o) => o.value));
const market = rows0(await json(await custCtx.request.get(`${API}/public/stores/${slug}`), 'store')).find((u) => u.place_name === 'Farmers market');
if (!opts.length || opts.some((v) => !v || new Date(v) < new Date(market.starts_at) || new Date(v) > new Date(market.ends_at)))
  throw new Error(`pickup times should be the market's only: ${opts.slice(0, 3)} (${market.starts_at})`);
await cust.locator('[data-test=when]').selectOption(opts[0]);
await cust.locator('[data-test=co-total]').getByText('$6.22').waitFor();  // 5.50 + 13% HST
await cust.locator('[data-test=co-name]').fill('Avery');
await cust.locator('[data-test=co-email]').fill('avery@example.com');
await cust.locator('[data-test=pay-in-store]').check();
await shot(cust, 'ts-08c-portal-checkout-ahead');
await cust.locator('[data-test=place-order]').click();
await cust.locator('[data-test=track-pickup]').getByText('Farmers market', { exact: false }).waitFor();
await cust.evaluate(() => Object.keys(localStorage).filter((k) => k.endsWith('.stop')).forEach((k) => localStorage.removeItem(k)));

step('a counter sale on the POS during the stop');
await pos.getByRole('button', { name: /Festival dog/ }).first().click();
await pos.waitForURL(/\/pos\/order\//);
await pos.locator('[data-test=pay]').click();
await pos.locator('[data-test=name-input]').fill('Jo');  // food trucks ask for a name to call
await pos.locator('[data-test=name-continue]').click();
const pay = pos.getByRole('dialog');
await pay.getByRole('button', { name: 'Pay in full' }).click();
await pay.getByRole('button', { name: 'No tip' }).click();
await pay.getByRole('button', { name: /Cash/ }).click();
await pay.getByRole('button', { name: 'Take cash' }).click();
await pay.getByText('Paid', { exact: true }).waitFor();
await pay.getByRole('button', { name: 'Done' }).click();
await pos.waitForURL(/\/pos\/new/);

step('the POS ends the stop: online ordering closes and the usual menu is back');
await pos.locator('[data-test=stop-button]').click();
await pos.getByRole('dialog').getByText('2 orders').waitFor();
await pos.getByRole('dialog').locator('[data-test=stop-end]').click();
await pos.locator('[data-test=stop-button]', { hasText: 'No stop' }).waitFor();
await pos.getByRole('button', { name: /Hot dog/ }).first().waitFor();
await cust.goto(`${base}/order/${slug}`);
await cust.locator('[data-test=find-us]').getByText("We're not parked anywhere right now.").waitFor();
const pub = await json(await custCtx.request.get(`${API}/public/stores/${slug}`), 'public store');
if (pub.is_open || pub.current_stop) throw new Error(`ordering should be closed after the stop: ${JSON.stringify(pub).slice(0, 200)}`);

// ---------- reports by stop ----------
step('Reports: sales by stop add up to the day, with labour split by stop');
// Cam's shift: an hour before the stop (setting up), then the stop until now
const started = new Date((await json(await api.get(`${API}/locations/${loc.id}/stops`, { headers: auth }), 'stops'))
  .find((x) => x.place_name === 'Ontario Place').starts_at);
await json(await api.post(`${API}/staff/time-entries`, { headers: auth, data: { employee_id: cam.id, location_id: loc.id,
  clock_in_at: new Date(started.getTime() - 3600_000).toISOString(), clock_out_at: new Date().toISOString() } }), 'shift');
const sales = await json(await api.get(`${API}/analytics/sales?period=today&compare=none&location_id=${loc.id}`, { headers: auth }), 'sales');
const net = sales.totals.find((k) => k.key === 'net_sales').value;
const rows = sales.by_stop ?? [];
const sum = rows.reduce((a, r) => a + r.net_cents, 0);
const op = rows.find((r) => r.place_name === 'Ontario Place');
if (!op || op.orders !== 1 || sum !== net)  // the cash sale; the online order is paid at pickup, so not a sale yet
  throw new Error(`by stop: ${JSON.stringify(rows)} vs net ${net}`);
const noStop = rows.find((r) => r.stop_id === null);
if (!(op.labour_cents >= 0) || !noStop || noStop.labour_cents < 2300 || op.labour_cents + noStop.labour_cents < 2400)
  throw new Error(`labour by stop: ${JSON.stringify(rows.map((r) => [r.place_name, r.labour_cents, r.labour_hours]))}`);
await admin.goto(`${base}/admin/reports?tab=sales&period=today`);
const byStop = admin.locator('[data-test=by-stop]');
await byStop.getByText('Ontario Place').waitFor();
await byStop.locator('[data-test="stop-labour-No stop"]').waitFor();
await byStop.scrollIntoViewIfNeeded();
await shot(admin, 'ts-09-reports-by-stop');

step('the schedule shows the ended stop with its orders, and the planned one still to come');
await admin.goto(`${base}/admin/stops`);
await admin.getByText('Last two weeks').waitFor();
await admin.getByText('2 orders').waitFor();
await admin.locator('[data-test=upcoming]').getByText('Farmers market').waitFor();
await shot(admin, 'ts-10-schedule-after');

await browser.close();
if (errors.length) { console.error('Console errors:\n' + errors.join('\n')); process.exit(1); }
console.log('truck stops walkthrough passed');
