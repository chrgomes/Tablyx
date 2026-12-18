// Walkthrough of catering (Phase 5) against a running stack: packages and settings in the back office, a customer's
// request, the staff quote, the customer's acceptance on their private link, the deposit at the POS, the production
// schedule and a cancellation preview.
// Usage: node e2e/catering.mjs [baseUrl] [ownerEmail] [ownerPassword] [screenshotDir]
// Expects the demo data (backend/scripts/seed_demo.py; PIN 2222 can take payments) and a storefront (e2e/online.mjs).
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
async function newPage(ctxOpts = {}) {
  const c = await browser.newContext({ viewport: { width: 1360, height: 900 }, deviceScaleFactor: scale, ...ctxOpts });
  const p = await c.newPage();
  p.on('pageerror', (e) => errors.push(e.message));
  p.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource|stripe/i.test(m.text())) errors.push(m.text()); });
  return p;
}
const local = (d) => { const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`; };

// ---------- back office: settings and a package ----------
const admin = await newPage();
step('owner signs in, opens Catering → Packages & settings and turns catering on');
await admin.goto(`${base}/admin/login`);
await admin.getByLabel('Email').fill(email);
await admin.getByLabel('Password').fill(password);
await admin.getByRole('button', { name: 'Sign in' }).click();
await admin.getByRole('link', { name: 'Catering' }).click();
await admin.locator('[data-test=new-catering]').waitFor();
await admin.getByRole('link', { name: 'Packages & settings' }).click();
await admin.locator('[data-test=save-settings]').waitFor();
if (!(await admin.locator('[data-test=enabled]').isChecked())) await admin.locator('[data-test=enabled]').check();
await admin.getByLabel('Minimum notice (hours)').fill('48');
await admin.getByLabel('Email new requests to').fill('');
await admin.locator('[data-test=save-settings]').click();
await admin.getByText('Catering settings saved').waitFor();

const pkgName = `Lunch buffet ${Date.now().toString().slice(-4)}`;
step(`create a per-person package "${pkgName}" with two items`);
await admin.locator('[data-test=new-package]').click();
await admin.locator('[data-test=pkg-name]').fill(pkgName);
await admin.locator('[data-test=pkg-price]').fill('24.50');
await admin.getByLabel('Description').fill('Hot buffet with salad and dessert, served in chafing dishes.');
await admin.getByLabel('Minimum people').fill('10');
await admin.locator('[data-test=pkg-add-item]').click();
await admin.getByLabel('Menu item').nth(0).selectOption({ index: 1 });
await admin.locator('[data-test=pkg-add-item]').click();
await admin.getByLabel('Item name').nth(1).fill('Seasonal salad');
await admin.getByLabel('Quantity').nth(1).fill('0.5');
await admin.getByLabel('Vegetarian').check();
await shot(admin, 'p5-01-package-editor');
await admin.locator('[data-test=pkg-save]').click();
await admin.getByText('Package saved').waitFor();
await admin.getByText(pkgName).waitFor();
await shot(admin, 'p5-02-settings-and-packages');

// ---------- customer request ----------
const staff = admin.context().request;
const login = await json(await staff.post(`${API}/auth/login`, { data: { email, password } }), 'api login');
const auth = { Authorization: `Bearer ${login.access_token}` };
const lid = (await json(await staff.get(`${API}/locations`, { headers: auth }), 'locations'))[0].id;
const slug = (await json(await staff.get(`${API}/locations/${lid}/storefront`, { headers: auth }), 'storefront')).slug;

const cust = await newPage({ viewport: { width: 900, height: 1000 } });
step(`customer opens /order/${slug}/catering and asks for a quote`);
await cust.goto(`${base}/order/${slug}/catering`);
await cust.locator('[data-test=req-submit]').waitFor();
const eventAt = new Date(Date.now() + 9 * 86400_000); eventAt.setHours(12, 0, 0, 0);
await cust.getByLabel('Event', { exact: true }).fill('Quarterly town hall');
await cust.locator('[data-test=req-at]').fill(local(eventAt));
await cust.locator('[data-test=req-guests]').fill('30');
await cust.getByLabel(`${pkgName} quantity`).fill('30');
await cust.getByLabel('Vegetarian guests').fill('6');
await cust.getByLabel('Gluten-free guests').fill('2');
await cust.getByLabel('Allergies').fill('One guest with a severe peanut allergy');
await cust.getByLabel('Anything else?').fill('Could we add coffee service? Budget about $1,000.');
await cust.locator('[data-test=req-name]').fill('Morgan Planner');
await cust.getByLabel('Company').fill('Northwind Ltd.');
await cust.locator('[data-test=req-email]').fill('morgan@example.com');
await cust.getByLabel('Phone').fill('416 555 0177');
await shot(cust, 'p5-03-customer-request-form');
await cust.locator('[data-test=req-submit]').click();
await cust.locator('[data-test=request-done]').waitFor();
const orderNum = (await cust.getByText(/Request #\d+ received/).innerText()).match(/#(\d+)/)[1];
const requestUrl = await cust.getByRole('link', { name: 'View your request' }).getAttribute('href');
await shot(cust, 'p5-04-customer-request-sent');

// ---------- staff turn it into a quote ----------
step(`staff open request #${orderNum}, add coffee as a custom line and send the quote`);
await admin.goto(`${base}/admin/catering`);
await admin.getByRole('button', { name: 'Requests' }).click();
await admin.locator(`[data-test=event-${orderNum}]`).click();
await admin.locator('[data-test=save-menu]').waitFor();
await admin.getByRole('button', { name: '+ Custom line' }).click();
await admin.getByLabel('Description').last().fill('Coffee & tea service');
await admin.getByLabel('Quantity').last().fill('30');
await admin.getByLabel('Unit price').last().fill('3.25');
await admin.locator('[data-test=save-menu]').click();
await admin.getByText('Menu saved').waitFor();
await shot(admin, 'p5-05-staff-event-editor');
await admin.locator('[data-test=send-quote]').click();
await admin.getByText('Quote sent').first().waitFor();
await admin.locator('[data-test=stage]', { hasText: 'Quote sent' }).waitFor();
const total = await admin.locator('[data-test=total]').innerText();

// ---------- customer accepts ----------
step(`customer opens the private link, sees ${total} and accepts`);
await cust.goto(requestUrl.replace(/^https?:\/\/[^/]+/, base));
await cust.locator('[data-test=accept]').waitFor();
if ((await cust.locator('[data-test=cust-total]').innerText()) !== total) throw new Error('customer total differs from staff total');
await shot(cust, 'p5-06-customer-quote');
await cust.locator('[data-test=accept-agree]').check();
await cust.locator('[data-test=accept]').click();
await cust.locator('[data-test=cust-stage]', { hasText: 'Deposit due' }).waitFor();
await shot(cust, 'p5-07-customer-accepted');

// ---------- POS: deposit ----------
step('a POS terminal takes the deposit in cash from the Catering tab');
const pos = await newPage({ viewport: { width: 1180, height: 820 } });
await json(await pos.context().request.post(`${API}/devices/register`, { headers: auth, data: { name: 'Catering walkthrough till', location_id: lid, role: 'pos' } }), 'register POS');
await pos.goto(`${base}/pos`);
await pos.getByText('Enter your PIN').waitFor();
for (const d of '2222') await pos.getByRole('button', { name: d, exact: true }).click();
await pos.getByRole('button', { name: 'Enter' }).click();
await pos.locator('[data-test=nav-catering]').click();
await pos.locator(`[data-test=pos-catering-${orderNum}]`).click();
await pos.locator('[data-test=preset-0]').waitFor();
await shot(pos, 'p5-08-pos-catering-deposit');
await pos.locator('[data-test=preset-0]').click();
await pos.getByRole('button', { name: 'Cash' }).click();
await pos.getByRole('button', { name: '$250.00' }).click();
await pos.getByRole('button', { name: 'Take cash' }).click();
await pos.locator('[data-test=change-due]').waitFor();
await shot(pos, 'p5-09-pos-deposit-paid');
await pos.getByRole('button', { name: 'Next payment' }).click().catch(() => undefined);
await pos.keyboard.press('Escape');

step('the order is confirmed and scheduled for the kitchen');
await admin.reload();
await admin.locator('[data-test=stage]', { hasText: 'Confirmed' }).waitFor();
await shot(admin, 'p5-10-staff-confirmed');

step('production schedule for the event day');
await admin.goto(`${base}/admin/catering/production`);
await admin.locator('[data-test=prod-day]').fill(eventAt.toLocaleDateString('en-CA'));
await admin.locator('[data-test=prod-day]').dispatchEvent('change');
await admin.locator('[data-test=prep]').waitFor();
await admin.getByText('peanut allergy').first().waitFor();
await shot(admin, 'p5-11-production-schedule');

step('cancellation preview: 9 days out, the deposit would be refunded in full');
await admin.goto(`${base}/admin/catering`);
await admin.locator(`[data-test=event-${orderNum}]`).click();
await admin.locator('[data-test=cancel]').click();
await admin.locator('[data-test=keep]').waitFor();
if ((await admin.locator('[data-test=keep]').innerText()).replace(/\s/g, '') !== '$0.00') throw new Error('expected nothing kept');
await shot(admin, 'p5-12-cancel-preview');
await admin.getByRole('button', { name: 'Keep the order' }).click();

await browser.close();
if (errors.length) { console.error('Browser errors:\n' + errors.join('\n')); process.exit(1); }
console.log(`OK: catering #${orderNum} requested, quoted (${total}), accepted, deposit taken, confirmed and scheduled.`);
