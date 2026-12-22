// Walkthrough of cash-only offline mode (quick service part 3) against a running stack: a food cart's tablet gets its
// offline kit while online, the network is cut, the POS reopens from the tablet's own copy, the cashier signs in
// with their PIN, opens the drawer, takes cash orders (no card button), closes the drawer, a kit past 72 hours stops
// sales, and when the network is back every order is uploaded once, even when the upload is sent again.
// Usage: node e2e/offline.mjs [baseUrl] [screenshotDir]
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
  if (errors.length) console.error('Console errors:\n' + errors.join('\n'));
  let n = 0;
  if (shots) for (const c of browser.contexts()) for (const p of c.pages()) await p.screenshot({ path: `${shots}/failure-${++n}.png` }).catch(() => undefined);
  await browser.close();
  process.exit(1);
});
async function json(res, what) {
  if (!res.ok()) throw new Error(`${what}: ${res.status()} ${(await res.text()).slice(0, 300)}`);
  return res.status() === 204 ? null : res.json();
}
let offline = false;
const watch = (p, who) => {
  p.on('pageerror', (e) => errors.push(`${who}: ${e.message}`));
  p.on('console', (m) => {
    if (m.type() !== 'error' || /Failed to load resource|net::ERR_INTERNET_DISCONNECTED|Vite server/.test(m.text())) return;  // the dev server's reload client
    if (offline && /HttpErrorResponse|status: 0|Unknown Error|ERR_INTERNET|WebSocket|ws:\/\//.test(m.text())) return;  // expected with no network
    errors.push(`${who}: ${m.text()}`);
  });
};
const pinIn = async (p, pin) => {
  for (const d of pin) await p.getByRole('button', { name: d, exact: true }).click();
  await p.getByRole('button', { name: 'Enter' }).click();
};

// ---------- sign up as a food cart ----------
const email = `cart-${Date.now()}@example.com`;
const password = 'walkthrough-pass-1';
const ownerCtx = await browser.newContext({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: scale });
const admin = await ownerCtx.newPage();
watch(admin, 'admin');
step('sign up as a cart or stand: offline cash mode is on by default');
await admin.goto(`${base}/admin/register`);
await admin.getByTestId('business-types').waitFor();
await admin.locator('label[for=bt-food_cart]').click();
await admin.getByLabel('Company name').fill('Corner Dogs Inc.');
await admin.getByLabel('Business name').fill('Corner Dogs');
await admin.getByLabel('Location name').fill('Market stand');
await admin.getByLabel('First name').fill('Tess');
await admin.getByLabel('Email').fill(email);
await admin.getByLabel('Password').fill(password);
await admin.getByRole('button', { name: 'Create account' }).click();
await admin.waitForURL((u) => u.pathname.startsWith('/admin') && !u.pathname.includes('register'));

const api = ownerCtx.request;
const login = await json(await api.post(`${API}/auth/login`, { data: { email, password } }), 'login');
const auth = { Authorization: `Bearer ${login.access_token}` };
const loc = (await json(await api.get(`${API}/locations`, { headers: auth }), 'locations'))[0];
if (!loc.offline_cash || !loc.counter_mode) throw new Error(`offline cash should be on for a cart: ${JSON.stringify(loc)}`);

step('menu and a cashier, set up through the API');
const rid = (await json(await api.get(`${API}/restaurants`, { headers: auth }), 'restaurants'))[0].id;
const cats = await json(await api.get(`${API}/tax-categories`, { headers: auth }), 'tax categories');
const food = cats.find((c) => c.code === 'food').id;
const product = async (name, cents) => json(await api.post(`${API}/products`, { headers: auth, data: {
  restaurant_id: rid, tax_category_id: food, name, base_price_cents: cents, is_quick_access: true } }), name);
const dog = await product('Hot dog', 600);
const pop = await product('Pop', 250);
const menu = await json(await api.post(`${API}/menus`, { headers: auth, data: { restaurant_id: rid, name: 'Stand', location_ids: [loc.id] } }), 'menu');
await json(await api.post(`${API}/menus/${menu.id}/categories`, { headers: auth, data: { name: 'Food', product_ids: [dog.id, pop.id] } }), 'category');
const roles = await json(await api.get(`${API}/roles`, { headers: auth }), 'roles');
await json(await api.post(`${API}/employees`, { headers: auth, data: { first_name: 'Cam', role_id: roles.find((r) => r.name === 'Server').id,
  pin: '4242', location_ids: [loc.id] } }), 'cashier');

// ---------- the tablet ----------
const posCtx = await browser.newContext({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: scale });
const device = await json(await posCtx.request.post(`${API}/devices/register`, { headers: auth, data: { name: 'Stand tablet', location_id: loc.id, role: 'pos' } }), 'register POS');
const devices = await json(await api.get(`${API}/devices`, { headers: auth }), 'devices');
if (!devices.find((d) => d.id === (device.device?.id ?? device.id))?.offline_enabled) throw new Error('the first POS tablet should become the offline tablet');

step('the admin shows offline cash mode on the location and the offline tablet in Devices');
await admin.goto(`${base}/admin/locations`);
await admin.getByRole('button', { name: 'Edit', exact: true }).first().click();
await admin.getByTestId('service-settings').waitFor();
if (!(await admin.locator('[data-test=offline-cash]').isChecked())) throw new Error('offline cash switch should be on');
await admin.locator('[data-test=offline-cash]').scrollIntoViewIfNeeded();
await shot(admin, 'off-01-location-setting');
await admin.getByRole('button', { name: 'Cancel' }).click();
await admin.goto(`${base}/admin/devices`);
if (!(await admin.locator('[data-test="offline-Stand tablet"]').isChecked())) throw new Error('the device should show as the offline tablet');
await shot(admin, 'off-02-devices');

const pos = await posCtx.newPage();
watch(pos, 'pos');
if (process.env.DEBUG) pos.on('requestfailed', (r) => console.log('  failed:', r.url(), r.failure()?.errorText));
step('the cashier signs in online: the tablet downloads its offline kit and keeps a copy of the app');
await pos.goto(`${base}/pos`);
await pos.getByText('Enter your PIN').waitFor();
const kitResp = pos.waitForResponse((r) => r.url().includes('/pos/offline/kit') && r.request().method() === 'POST');
await pinIn(pos, '4242');
await pos.waitForURL(/\/pos\/new/);
const kit = await (await kitResp).json();
if (kit.number_end - kit.number_start !== 299) throw new Error(`unexpected number block: ${kit.number_start}-${kit.number_end}`);
await pos.evaluate(() => navigator.serviceWorker.ready);
await pos.waitForTimeout(3000);  // let the service worker store the files the page loaded
const cached = await pos.evaluate(async () => (await (await caches.open('tablyx-app-v1')).keys()).length);
if (cached < 3) throw new Error(`the app was not stored on the tablet (${cached} files)`);

// ---------- no internet ----------
step('the network is cut and the tablet restarts: the POS opens from the tablet and asks for a PIN');
offline = true;
await posCtx.setOffline(true);
await pos.reload();
await pos.locator('[data-test=offline-badge]').waitFor({ timeout: 20000 });
await pos.getByText('Enter your PIN').waitFor();
await shot(pos, 'off-03-offline-pin');
await pinIn(pos, '9999');
await pos.locator('[data-test=offline-pin-error]').waitFor();
await pinIn(pos, '4242');
await pos.locator('[data-test=offline-products]').waitFor();
if (await pos.getByRole('button', { name: /Card/ }).count()) throw new Error('there should be no card button offline');

step('the cashier opens the drawer with $100');
await pos.locator('[data-test=offline-drawer]').click();
await pos.locator('[data-test=offline-float]').fill('100');
await pos.locator('[data-test=offline-open-drawer]').click();

step('two hot dogs and a pop to go for Lee: HST and 5-cent rounding worked out on the tablet');
await pos.locator('[data-product="Hot dog"]').click();
await pos.locator('[data-product="Hot dog"]').click();
await pos.locator('[data-product="Pop"]').click();
await pos.locator('[data-test=offline-name]').fill('Lee');
await pos.getByText('$16.39').waitFor();  // 14.50 + 13% HST (1.885 rounds half up to 1.89)
await shot(pos, 'off-04-offline-order');
await pos.locator('[data-test=offline-pay]').click();
await pos.locator('[data-test=offline-due]').getByText('$16.40').waitFor();
await pos.locator('[data-tender="2000"]').click();
await pos.locator('[data-test=offline-change]').getByText('$3.60').waitFor();
await shot(pos, 'off-05-cash');
await pos.locator('[data-test=offline-take-cash]').click();
const first = Number((await pos.locator('[data-test=offline-done-number]').innerText()).replace('#', ''));
if (first !== kit.number_start) throw new Error(`first offline order should be #${kit.number_start}, got #${first}`);
await shot(pos, 'off-06-paid');

step('the paid screen shows a QR receipt and takes an email for later');
const qr = pos.locator('[data-test=offline-qr]');
await qr.waitFor();
const receiptUrl = await qr.getAttribute('data-link');
if (!/\/r\/[A-Za-z0-9_-]{22}#/.test(receiptUrl ?? '')) throw new Error(`QR receipt link: ${receiptUrl}`);
await pos.locator('[data-test=offline-email]').fill('lee@example.com');
await pos.locator('[data-test=offline-email-send]').click();
await pos.locator('[data-test=offline-email-queued]').getByText('lee@example.com').waitFor();
await shot(pos, 'off-06b-qr-receipt');

step("the customer's phone opens the QR receipt while the tablet is still offline");
const phoneCtx = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: scale, isMobile: true });
const phone = await phoneCtx.newPage();
await phone.goto(receiptUrl);
await phone.locator('[data-test=receipt]').getByText('Hot dog').first().waitFor();
await phone.locator('[data-test=receipt]').getByText('$16.39').first().waitFor();
await phone.locator('[data-test=receipt-pending]').waitFor();  // not uploaded yet: the copy in the link
await shot(phone, 'off-06c-phone-receipt-offline');
await pos.locator('[data-test=offline-next]').click();

step('a second sale, exact cash');
await pos.locator('[data-product="Hot dog"]').click();
await pos.locator('[data-test=offline-pay]').click();
await pos.locator('[data-test=offline-due]').getByText('$6.80').waitFor();  // 6.00 + 0.78 = 6.78 -> 6.80
await pos.locator('[data-test=offline-take-cash]').click();
await pos.locator('[data-test=offline-next]').click();
await pos.locator('[data-test=unsynced]').getByText('2 not yet synced').waitFor();

step('the drawer is closed with a blind count, 5 cents short');
await pos.locator('[data-test=offline-drawer]').click();
await pos.locator('[data-test=offline-counted]').fill('123.15');  // 100 + 16.40 + 6.80 = 123.20
await pos.locator('[data-test=offline-close-drawer]').click();
await pos.locator('[data-test=offline-over-short]').getByText('Short $0.05').waitFor();
await shot(pos, 'off-07-drawer-closed');
await pos.getByRole('button', { name: 'Done' }).click();

step('after 72 hours without a connection the tablet stops new sales and says why');
const realUntil = await pos.evaluate(() => new Promise((resolve, reject) => {
  const req = indexedDB.open('tablyx-offline', 1);
  req.onsuccess = () => {
    const t = req.result.transaction('kv', 'readwrite'), s = t.objectStore('kv'), g = s.get('state');
    g.onsuccess = () => { const v = g.result; const old = v.kit.valid_until; v.kit.valid_until = new Date(Date.now() - 60000).toISOString(); s.put(v, 'state'); t.oncomplete = () => resolve(old); };
  };
  req.onerror = () => reject(req.error);
}));
await pos.reload();
await pos.getByText('Enter your PIN').waitFor();
await pinIn(pos, '4242');
await pos.locator('[data-test=offline-blocked]').getByText(/more than 72 hours/).waitFor();
await shot(pos, 'off-08-expired');
void realUntil;

// ---------- back online ----------
step('the network is back: the offline orders upload by themselves');
const syncBodies = [], syncResults = [];
pos.on('request', (r) => { if (r.url().includes('/pos/offline/sync')) syncBodies.push(r.postData()); });
pos.on('response', async (r) => { if (r.url().includes('/pos/offline/sync') && r.ok()) syncResults.push(...(await r.json()).results); });
await posCtx.setOffline(false);
offline = false;
await pos.getByText('Enter your PIN').waitFor({ timeout: 40000 });  // the usual lock screen once the server answers
const pauth = { Authorization: `Bearer ${(await json(await posCtx.request.post(`${API}/auth/pin-login`, { data: { pin: '4242' } }), 'pin login')).access_token}` };
let synced = [];
for (let i = 0; i < 40 && synced.length < 2; i++) {
  await pos.waitForTimeout(1000);
  const orders = await json(await posCtx.request.get(`${API}/orders`, { headers: pauth }), 'orders');
  synced = (orders.items ?? orders).filter((o) => o.synced_at);
}
if (synced.length !== 2) throw new Error(`expected 2 synced orders, got ${synced.length}`);
const lee = synced.find((o) => o.customer_name === 'Lee');
if (!lee || lee.order_number !== kit.number_start || lee.status !== 'closed' || lee.total_cents !== 1639) {
  throw new Error(`unexpected synced order: ${JSON.stringify(lee)}`);
}
if (synced.some((o) => o.sync_note)) throw new Error(`no notes expected: ${synced.map((o) => o.sync_note).join(' | ')}`);
await pos.locator('[data-test=locked-unsynced]').waitFor({ state: 'detached', timeout: 15000 });

step('the QR receipt now shows the copy on file, and the receipt email was taken with the upload');
await phone.reload();
await phone.locator('[data-test=receipt-confirmed]').waitFor();
await phone.locator('[data-test=receipt]').getByText('$16.39').first().waitFor();
await shot(phone, 'off-09b-phone-receipt-confirmed');
// a cart's plan has no online ordering, so no messages log: the upload result says the email was taken
const mail = syncResults.find((r) => r.type === 'receipt_email');
if (!mail || mail.status !== 'saved' || mail.order_number !== kit.number_start) throw new Error(`receipt email not saved: ${JSON.stringify(syncResults)}`);
await phoneCtx.close();

step('sending the same upload again saves nothing twice');
if (!syncBodies.length) throw new Error('no upload was seen');
for (const body of syncBodies) {
  const out = await json(await posCtx.request.post(`${API}/pos/offline/sync`, { data: JSON.parse(body) }), 'resync');
  if (out.results.some((r) => r.status !== 'duplicate')) throw new Error(`re-sent upload should be all duplicates: ${JSON.stringify(out.results)}`);
}
const again = await json(await posCtx.request.get(`${API}/orders`, { headers: pauth }), 'orders');
if ((again.items ?? again).filter((o) => o.synced_at).length !== 2) throw new Error('orders were saved twice');
const status = await json(await api.get(`${API}/locations/${loc.id}/offline`, { headers: auth }), 'offline status');
if (!status.last_sync_at) throw new Error(`status should show the last sync: ${JSON.stringify(status)}`);

step('the cashier signs in online again: a fresh kit lifts the 72-hour stop');
await pinIn(pos, '4242');
await pos.waitForURL(/\/pos\/new/);
await shot(pos, 'off-09-online-again');

step("the owner's Offline tablet page: the tablet, its last upload and the receipt email");
await admin.goto(`${base}/admin/offline`);
await admin.locator('[data-test=offline-device]').getByText('Stand tablet').waitFor();
await admin.locator('[data-test=offline-last-sync]').getByText('2 offline sales').waitFor();
await admin.locator('[data-test=offline-receipt-emails]').getByText('lee@example.com').waitFor();
await admin.locator('[data-test=offline-flagged]').getByText('Nothing to check.').waitFor();
if (await admin.locator('[data-test=offline-uploads] tbody tr').count() < 1) throw new Error('uploads should be listed');
await shot(admin, 'off-10-owner-offline-page');

await browser.close();
if (errors.length) { console.error('Console errors:\n' + errors.join('\n')); process.exit(1); }
console.log('offline cash walkthrough passed');
