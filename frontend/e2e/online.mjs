// End-to-end walkthrough of Phase 4 (online ordering, QR table ordering) against a running stack.
// Usage: node e2e/online.mjs [baseUrl] [ownerEmail] [ownerPassword] [screenshotDir]
// Expects the demo data (backend/scripts/seed_demo.py); registers its own browser as a POS terminal. Online card payments are not exercised (Stripe not configured):
// customers pay in store / at the table.
import { createRequire } from 'node:module';
const { chromium } = createRequire(import.meta.url)('playwright');

const [base = 'http://localhost:4200', email = 'owner@example.com', password = 'demo-password-123', shots = ''] = process.argv.slice(2);
const scale = Number(process.env.SHOT_SCALE ?? 1);
const browser = await chromium.launch();
const errors = [];
const step = (s) => console.log('•', s);
async function newPage(viewport = { width: 1280, height: 860 }, mobile = false) {
  const c = await browser.newContext({ viewport, deviceScaleFactor: scale, hasTouch: mobile, isMobile: mobile });
  const p = await c.newPage();
  p.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
  p.on('pageerror', (e) => errors.push(String(e)));
  p.on('dialog', (d) => d.accept());
  return p;
}
const shot = async (p, name) => { if (!shots) return; await p.waitForTimeout(500); await p.screenshot({ path: `${shots}/${name}.png` }); };
process.on('uncaughtException', async (e) => {
  console.error('FAILED:', e.message.split('\n').slice(0, 3).join(' | '));
  let n = 0;
  if (shots) for (const c of browser.contexts()) for (const p of c.pages()) await p.screenshot({ path: `${shots}/failure-${++n}.png` }).catch(() => undefined);
  await browser.close();
  process.exit(1);
});

// ---------- back office ----------
const admin = await newPage();
step('owner signs in and opens Online ordering');
await admin.goto(`${base}/admin/login`);
await admin.getByLabel('Email').fill(email);
await admin.getByLabel('Password').fill(password);
await admin.getByRole('button', { name: 'Sign in' }).click();
await admin.getByRole('link', { name: 'Online ordering' }).click();
await admin.locator('[data-test=sf-slug]').waitFor();

step('turn on online ordering: staff accept orders, own-driver delivery, QR table ordering');
if (!(await admin.locator('[data-test=sf-enabled]').isChecked())) await admin.locator('[data-test=sf-enabled]').check();
await admin.locator('[data-test=sf-slug]').fill('ember-king-st');
await admin.locator('[data-test=sf-accept]').selectOption('manual');
if (!(await admin.locator('[data-test=sf-delivery]').isChecked())) await admin.locator('[data-test=sf-delivery]').check();
await admin.getByLabel('Fee ($)').fill('4.99');
await admin.getByLabel('Postal areas served').fill('M5H, M5V');
if (!(await admin.locator('[data-test=sf-qr]').isChecked())) await admin.locator('[data-test=sf-qr]').check();
await admin.locator('[data-test=sf-save]').click();
await admin.getByText('Saved').first().waitFor();
// opening hours: every day 00:00–24:00 through the API (the time inputs are exercised by hand)
await shot(admin, 'p4-01-admin-online-settings');

const api = admin.context().request;
const login = await (await api.post(`${base}/api/v1/auth/login`, { data: { email, password } })).json();
const auth = { Authorization: `Bearer ${login.access_token}` };
const locs = await (await api.get(`${base}/api/v1/locations`, { headers: auth })).json();
const lid = locs[0].id;
const sf = await (await api.get(`${base}/api/v1/locations/${lid}/storefront`, { headers: auth })).json();
if (!sf.enabled || sf.slug !== 'ember-king-st' || sf.delivery_fee_cents !== 499) throw new Error('settings not saved: ' + JSON.stringify(sf).slice(0, 200));
const hours = Object.fromEntries([...Array(7).keys()].map((d) => [String(d), [['00:00', '24:00']]]));
const body = { ...sf, hours };
for (const k of ['location_id', 'public_url', 'online_payments_ready', 'email_configured', 'sms_configured', 'updated_at']) delete body[k];
const put = await api.put(`${base}/api/v1/locations/${lid}/storefront`, { headers: auth, data: body });
if (!put.ok()) throw new Error('hours: ' + (await put.text()));

step('a promo code');
await admin.locator('[data-test=tab-promos]').click();
await admin.locator('tbody tr').first().waitFor();  // the list has loaded (a code, or "No promo codes")
if (!(await admin.locator('td', { hasText: 'WELCOME10' }).count())) {
  await admin.locator('[data-test=add-promo]').click();
  await admin.locator('[data-test=promo-code]').fill('WELCOME10');
  await admin.locator('[data-test=promo-value]').fill('10');
  await admin.locator('[data-test=promo-save]').click();
}
await admin.locator('td', { hasText: 'WELCOME10' }).waitFor();
await shot(admin, 'p4-02-admin-promos');

step('printable table QR codes');
await admin.locator('[data-test=tab-qr]').click();
await admin.locator('.qr-card', { hasText: 'Table 5' }).locator('svg').waitFor();
await shot(admin, 'p4-03-admin-qr-codes');
const qrUrl = await admin.locator('.qr-card', { hasText: 'Table 5' }).locator('.text-break').innerText();
await admin.locator('[data-test=tab-couriers]').click();
await admin.getByText('Uber Direct').first().waitFor();
await shot(admin, 'p4-04-admin-couriers');

// ---------- customer: pickup order ----------
step('customer opens the ordering page on a phone');
const cust = await newPage({ width: 390, height: 844 }, true);
await cust.goto(`${base}/order/ember-king-st`);
await cust.getByRole('heading', { name: /Ember/ }).first().waitFor();
await cust.locator('[data-test="product-Ember Burger"]').click();
const dlg = cust.getByRole('dialog');
await dlg.getByRole('button', { name: /^Medium$/ }).click();
await dlg.getByRole('button', { name: /^Fries/ }).click();
await dlg.locator('[data-test=product-add]').click();
await cust.locator('[data-test="product-Poutine"]').click();
await cust.locator('[data-test=cart-line]').nth(1).waitFor({ state: 'attached' });
await shot(cust, 'p4-05-portal-menu');

step('checkout: pickup, promo code, pay at pickup');
await cust.goto(`${base}/order/ember-king-st/checkout`);
await cust.locator('[data-test=co-name]').fill('Casey Customer');
await cust.locator('[data-test=co-email]').fill('casey@example.com');
await cust.locator('[data-test=co-promo]').fill('welcome10');
await cust.getByRole('button', { name: 'Apply' }).click();
await cust.getByText('−').first().waitFor();
await cust.locator('[data-test=pay-in-store]').check();
await shot(cust, 'p4-06-portal-checkout');
await cust.locator('[data-test=place-order]').click();
await cust.locator('[data-test=track-stage]', { hasText: 'Order received' }).waitFor();
const orderNum = (await cust.getByText(/Order #\d+/).first().innerText()).match(/#(\d+)/)[1];
await shot(cust, 'p4-07-portal-tracking-received');

// ---------- POS: accept ----------
step(`POS: #${orderNum} waits on the Online screen; accept it (15 min)`);
const pos = admin;  // this browser becomes a POS terminal
await pos.goto(`${base}/admin/devices`);
await pos.getByRole('button', { name: 'Register this device' }).click();
await pos.getByLabel('Name', { exact: true }).fill('Online walkthrough till');
await pos.getByRole('button', { name: 'Register', exact: true }).click();
await pos.getByText('This browser is registered').waitFor();
await pos.goto(`${base}/pos`);
await pos.getByText('Enter your PIN').waitFor();
for (const d of '2222') await pos.getByRole('button', { name: d, exact: true }).click();
await pos.getByRole('button', { name: 'Enter' }).click();
await pos.locator('[data-test=online-count]').waitFor();
await pos.locator('[data-test=nav-online]').click();
const card = pos.locator(`[data-test=online-order-${orderNum}]`);
await card.waitFor();
await shot(pos, 'p4-08-pos-online-new');
await card.locator('[data-test=accept]').click();
await pos.locator('[data-test=accept-15]').click();
await card.getByText('New').waitFor({ state: 'detached' });

step('customer sees it being prepared');
await cust.reload();
await cust.locator('[data-test=track-stage]', { hasText: 'Being prepared' }).waitFor();
await shot(cust, 'p4-09-portal-tracking-preparing');

// ---------- customer: delivery order rejected ----------
step('a delivery order outside the area is refused at checkout; inside it is accepted, then rejected by staff');
await cust.goto(`${base}/order/ember-king-st`);
await cust.locator('[data-test=mode-delivery]').click();
await cust.locator('[data-test="product-Fish & Chips"]').click();
await cust.goto(`${base}/order/ember-king-st/checkout`);
await cust.locator('[data-test=co-name]').fill('Dana Delivery');
await cust.locator('[data-test=co-email]').fill('dana@example.com');
await cust.locator('[data-test=co-phone]').fill('416 555 0144');
await cust.locator('[data-test=co-line1]').fill('100 Queen St W');
await cust.locator('[data-test=co-city]').fill('Toronto');
await cust.locator('[data-test=co-postal]').fill('K1A 0B1');
await cust.locator('[data-test=co-postal]').blur();
await cust.getByText("we don't deliver to that postal code").waitFor();
await cust.locator('[data-test=co-postal]').fill('M5H 2N2');
await cust.locator('[data-test=co-postal]').blur();
await cust.getByText("we don't deliver to that postal code").waitFor({ state: 'detached' });
await cust.locator('[data-test=pay-in-store]').check();
await cust.locator('[data-test=place-order]').click();
await cust.locator('[data-test=track-stage]', { hasText: 'Order received' }).waitFor();
const delNum = (await cust.getByText(/Order #\d+/).first().innerText()).match(/#(\d+)/)[1];
const delCard = pos.locator(`[data-test=online-order-${delNum}]`);
await delCard.waitFor();
await delCard.locator('[data-test=reject]').click();
await pos.getByRole('dialog').getByRole('button', { name: 'Item unavailable' }).click();
await pos.locator('[data-test=reject-confirm]').click();
await delCard.waitFor({ state: 'detached' });
await cust.reload();
await cust.locator('[data-test=track-stage]', { hasText: 'Declined' }).waitFor();

// ---------- QR table ordering ----------
step('a guest scans table 5, orders, and calls a server');
const guest = await newPage({ width: 390, height: 844 }, true);
await guest.goto(qrUrl.replace(/^https?:\/\/[^/]+/, base));
await guest.locator('[data-test="tproduct-House Lager"]').waitFor();
await guest.locator('[data-test="tproduct-House Lager"]').click();
await guest.locator('[data-test="tproduct-Butter Tart"]').click();
await guest.locator('[data-test=table-cart]').click();
await shot(guest, 'p4-10-qr-cart');
await guest.locator('[data-test=table-send]').click();
await guest.getByText('Total').waitFor();
await guest.locator('[data-test=table-assist]').click();
await guest.getByRole('button', { name: 'Call my server' }).click();
await shot(guest, 'p4-11-qr-bill');

step('the POS shows the table call; the server marks it done');
await pos.locator('[data-test=assist-button]').waitFor();
await pos.locator('[data-test=assist-button]').click();
await shot(pos, 'p4-12-pos-table-call');
await pos.locator('[data-test=assist-done]').first().click();
await pos.locator('[data-test=assist-button]').waitFor({ state: 'detached' });

step('customer messages log');
await pos.goto(`${base}/admin/online`);
await pos.locator('[data-test=tab-messages]').click();
await pos.getByText('confirmed').first().waitFor();
await shot(pos, 'p4-13-admin-messages');

await browser.close();
const real = errors.filter((e) => !/Failed to load resource: the server responded with a status of (400|401|403|404|409)/.test(e));
if (real.length) { console.error('Console errors:\n' + real.join('\n')); process.exit(1); }
console.log('Online walkthrough passed');
