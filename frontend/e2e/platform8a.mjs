// Walkthrough of Phase 8a (platform portal, plans, limits) against a running stack.
// A Tablyx staff member signs in to /platform for the first time: password, authenticator-app setup (the code is
// worked out here from the key shown on screen), recovery codes. They find the demo restaurant, move it to Starter
// with a reason, give it one extra location, add a note, suspend and reactivate it, and set up a new restaurant.
// The restaurant owner then sees the Starter plan, its limits and the hidden areas; adding a second location is
// refused with a link to the plans. Finally the demo goes back to Group, as it was.
// Needs a freshly reset demo (scripts/reset_demo.py): the demo platform user must not have set up two-step sign-in.
// Usage: node e2e/platform8a.mjs [baseUrl] [ownerEmail] [ownerPassword] [screenshotDir]
import { createHmac } from 'node:crypto';
import { createRequire } from 'node:module';
const { chromium } = createRequire(import.meta.url)('playwright');

const [base = 'http://localhost:4200', email = 'owner@example.com', password = 'demo-password-123', shots = ''] = process.argv.slice(2);
const PLATFORM_EMAIL = process.env.PLATFORM_EMAIL ?? 'platform@example.com';
const PLATFORM_PASSWORD = process.env.PLATFORM_PASSWORD ?? 'demo-platform-pass';
const scale = Number(process.env.SHOT_SCALE ?? 1);
const API = `${base}/api/v1`;
const browser = await chromium.launch();
const errors = [];
const step = (s) => console.log('•', s);
const shot = async (p, name) => { if (!shots) return; await p.waitForTimeout(600); await p.screenshot({ path: `${shots}/${name}.png`, fullPage: true }); };
process.on('uncaughtException', async (e) => {
  console.error('FAILED:', e.message.split('\n').slice(0, 3).join(' | '));
  let n = 0;
  if (shots) for (const c of browser.contexts()) for (const p of c.pages()) await p.screenshot({ path: `${shots}/failure-${++n}.png` }).catch(() => undefined);
  await browser.close();
  process.exit(1);
});
async function json(res, what) {
  if (!res.ok()) throw new Error(`${what}: ${res.status()} ${(await res.text()).slice(0, 300)}`);
  return res.json();
}
function watch(p) {
  p.on('pageerror', (e) => errors.push(e.message));
  // 401/403 responses the walkthrough provokes on purpose show up as failed resources
  p.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource|stripe/i.test(m.text())) errors.push(m.text()); });
  return p;
}
const assert = (ok, what) => { if (!ok) throw new Error(what); };

/** RFC 6238 code (SHA-1, 6 digits, 30 s) from a base32 key, `ahead` steps from now. */
function totp(secret, ahead = 0) {
  const alpha = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
  let bits = '';
  for (const c of secret.replace(/=+$/, '').toUpperCase()) bits += alpha.indexOf(c).toString(2).padStart(5, '0');
  const key = Buffer.from(bits.match(/.{8}/g).map((b) => parseInt(b, 2)));
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000) + ahead));
  const h = createHmac('sha1', key).update(counter).digest();
  const o = h[h.length - 1] & 0xf;
  return String((h.readUInt32BE(o) & 0x7fffffff) % 1_000_000).padStart(6, '0');
}

const desk = await browser.newContext({ viewport: { width: 1360, height: 900 }, deviceScaleFactor: scale });
const p = watch(await desk.newPage());

step('Platform sign-in page carries the Tablyx logo; a restaurant account cannot sign in here');
await p.goto(`${base}/platform`);
await p.getByRole('heading', { name: 'Tablyx staff sign-in' }).waitFor();
await p.getByAltText('Tablyx').waitFor();
await shot(p, '8a-platform-login');
await p.getByLabel('Email').fill(email);
await p.getByLabel('Password').fill(password);
await p.getByRole('button', { name: 'Continue' }).click();
await p.getByTestId('error').getByText('Invalid email or password').waitFor();

step('First sign-in: password, then set up the authenticator app (QR code and key), then recovery codes');
await p.getByLabel('Email').fill(PLATFORM_EMAIL);
await p.getByLabel('Password').fill(PLATFORM_PASSWORD);
await p.getByRole('button', { name: 'Continue' }).click();
await Promise.race([p.getByRole('heading', { name: 'Set up two-step sign-in' }).waitFor(), p.getByRole('heading', { name: 'Enter your code' }).waitFor()]);
assert(await p.getByRole('heading', { name: 'Set up two-step sign-in' }).isVisible(),
  'the demo platform user has already set up two-step sign-in: reset the demo (scripts/reset_demo.py) and run again');
await p.getByAltText('QR code for the authenticator app').waitFor();
assert(await p.getByAltText('QR code for the authenticator app').evaluate((i) => i.complete && i.naturalWidth > 0), 'the QR code image loads');
const secret = (await p.getByTestId('totp-secret').textContent()).trim();
await shot(p, '8a-platform-setup');
await p.getByLabel('Code from the app').fill('000000');
await p.getByRole('button', { name: 'Confirm' }).click();
await p.getByTestId('error').getByText('That code is not right').waitFor();
await p.getByLabel('Code from the app').fill(totp(secret));
await p.getByRole('button', { name: 'Confirm' }).click();
await p.getByRole('heading', { name: 'Save your recovery codes' }).waitFor();
const codes = await p.getByTestId('recovery-codes').locator('li').allTextContents();
assert(codes.length === 10, 'ten recovery codes');
await p.getByRole('button', { name: 'I have saved them' }).click();
await p.getByRole('heading', { name: /^Welcome/ }).waitFor();
await shot(p, '8a-platform-home');

step('Sign out and back in with a code from the app (each code works once)');
await p.getByRole('button', { name: 'Sign out' }).click();
await p.getByRole('heading', { name: 'Tablyx staff sign-in' }).waitFor();
await p.getByLabel('Email').fill(PLATFORM_EMAIL);
await p.getByLabel('Password').fill(PLATFORM_PASSWORD);
await p.getByRole('button', { name: 'Continue' }).click();
await p.getByRole('heading', { name: 'Enter your code' }).waitFor();
await p.getByLabel('Code').fill(totp(secret, 1));
await p.getByRole('button', { name: 'Sign in' }).click();
await p.getByRole('heading', { name: /^Welcome/ }).waitFor();
assert(Number(await p.getByTestId('tenant-count').textContent()) >= 1, 'restaurant count');

step('Restaurants: search finds the demo; its detail page shows plan, usage and features');
await p.getByRole('link', { name: 'Restaurants' }).first().click();
await p.getByLabel('Search').fill(email);
await p.getByRole('button', { name: 'Search' }).click();
await p.locator('[data-testid=tenants] tbody tr').first().waitFor();
await shot(p, '8a-platform-tenants');
await p.locator('[data-testid=tenants] tbody tr').first().click();
await p.getByTestId('plan-name').getByText('Group').waitFor();
assert(await p.locator('[data-limit=locations]').isVisible(), 'usage bars');
const statusBefore = (await p.getByTestId('status').textContent()).trim();

step('Move it to Starter with a reason: online ordering, catering and analytics extras are no longer included');
await p.getByLabel('Move to plan').selectOption('starter');
await p.getByLabel('Reason').first().fill('e2e walkthrough: downgrade check');
await p.getByRole('button', { name: 'Change plan' }).click();
await p.getByTestId('plan-name').getByText('Starter').waitFor();
await p.locator('[data-feature=online_ordering] .bi-dash-circle').waitFor();

step('Give it one extra location for a while, add a note');
await p.getByTestId('override-form').getByLabel('Allow more').selectOption('locations');
await p.getByTestId('override-form').getByLabel('How many').fill('1');
await p.getByTestId('override-form').getByLabel('Reason').fill('e2e walkthrough: second patio site');
await p.getByTestId('override-form').getByRole('button', { name: 'Add' }).click();
await p.getByTestId('overrides').getByText('+1 location', { exact: true }).waitFor();
await p.locator('[data-limit=locations]').getByText('1 of 2').waitFor();
await p.getByLabel('New note').fill('Called the owner about the patio location.');
await p.getByRole('button', { name: 'Add note' }).click();
await p.getByTestId('notes').getByText('Called the owner about the patio location.').waitFor();
await p.getByTestId('tenant-audit').getByText('override_added').waitFor();
await shot(p, '8a-platform-tenant');

step('End the extra location: the restaurant is back to the Starter limit');
await p.getByTestId('overrides').getByRole('button', { name: 'End' }).first().click();
await p.getByTestId('ask-reason').fill('e2e walkthrough: patio cancelled');
await p.getByTestId('ask-confirm').click();
await p.locator('[data-limit=locations]').getByText('1 of 1').waitFor();

step('The owner sees the Starter plan: Insights and Alerts are hidden, and a second location is refused');
const owner = watch(await (await browser.newContext({ viewport: { width: 1360, height: 900 }, deviceScaleFactor: scale })).newPage());
await owner.goto(`${base}/admin/login`);
await owner.getByAltText('Tablyx').waitFor();  // logo on the restaurant sign-in page
await shot(owner, '8a-admin-login');
await owner.getByLabel('Email').fill(email);
await owner.getByLabel('Password').fill(password);
await owner.getByRole('button', { name: 'Sign in' }).click();
await owner.getByRole('heading', { name: 'Today' }).waitFor();
assert(await owner.getByRole('link', { name: 'Insights & forecasts' }).count() === 0, 'Insights hidden on Starter');
assert(await owner.getByRole('link', { name: 'Online ordering' }).count() === 0, 'Online ordering hidden on Starter');
await owner.goto(`${base}/admin/alerts`);
await owner.getByTestId('feature-needed').waitFor();
await owner.getByTestId('current-plan').getByText('Starter').waitFor();
await owner.locator('[data-plan=growth]').getByText('Includes it').waitFor();
await owner.locator('[data-limit=locations]').getByText('1 of 1').waitFor();
await shot(owner, '8a-admin-plan');
const ownerApi = (await browser.newContext()).request;
const tok = (await json(await ownerApi.post(`${API}/auth/login`, { data: { email, password } }), 'owner login')).access_token;
const refused = await ownerApi.post(`${API}/locations`, { headers: { Authorization: `Bearer ${tok}` },
  data: { restaurant_id: (await json(await ownerApi.get(`${API}/restaurants`, { headers: { Authorization: `Bearer ${tok}` } }), 'restaurants'))[0].id,
    name: 'Second site', province: 'ON', timezone: 'America/Toronto' } });
assert(refused.status() === 403 && (await refused.json()).error.code === 'plan_limit', 'second location refused with plan_limit');

step('Suspend the restaurant: the owner is signed out; reactivate restores it');
await p.getByRole('button', { name: 'Suspend' }).click();
await p.getByTestId('ask-reason').fill('e2e walkthrough: suspension check');
await p.getByTestId('ask-confirm').click();
await p.getByTestId('suspended').waitFor();
const blocked = await ownerApi.get(`${API}/auth/me`, { headers: { Authorization: `Bearer ${tok}` } });
assert(blocked.status() === 401 || blocked.status() === 403, `suspended tenant still answers /auth/me (${blocked.status()})`);
await p.getByRole('button', { name: 'Reactivate' }).click();
await p.getByTestId('ask-reason').fill('e2e walkthrough: suspension check over');
await p.getByTestId('ask-confirm').click();
await p.getByTestId('status').getByText(statusBefore, { exact: true }).waitFor();

step('Back to Group, as the demo was');
await p.getByLabel('Move to plan').selectOption('group');
await p.getByLabel('Reason').first().fill('e2e walkthrough: restore demo plan');
await p.getByRole('button', { name: 'Change plan' }).click();
await p.getByTestId('plan-name').getByText('Group').waitFor();
await p.getByTestId('tenant-audit').getByText('plan_changed').first().waitFor();

step('Set up a new restaurant: the temporary password is shown once and works');
await p.getByRole('link', { name: 'Restaurants' }).first().click();
await p.getByRole('link', { name: 'Set up a restaurant' }).click();
const newEmail = `owner+${Date.now()}@example.com`;
await p.getByLabel('Company name').fill('Northern Bowl Inc.');
await p.getByLabel('Restaurant name').fill('Northern Bowl');
await p.getByLabel('First location').fill('Main');
await p.getByLabel('Province').selectOption('BC');
await p.getByLabel('Owner first name').fill('Nora');
await p.getByLabel('Owner email').fill(newEmail);
await p.getByLabel('Plan').selectOption('starter');
await p.getByLabel(/^Reason/).fill('e2e walkthrough: onboarding check');
await p.getByRole('button', { name: 'Create restaurant' }).click();
const temp = (await p.getByTestId('temp-password').textContent()).trim();
await shot(p, '8a-platform-onboarded');
await json(await ownerApi.post(`${API}/auth/login`, { data: { email: newEmail, password: temp } }), 'new owner signs in');

step('Plans, platform staff and the audit log');
await p.getByRole('link', { name: 'Plans' }).click();
await p.locator('[data-plan=growth]').waitFor();
await shot(p, '8a-platform-plans');
await p.getByRole('link', { name: 'Platform staff' }).click();
await p.getByTestId('platform-staff').getByText(PLATFORM_EMAIL).waitFor();
await p.getByRole('link', { name: 'Audit log' }).click();
await p.getByTestId('platform-audit').getByText('platform.tenant_suspended').first().waitFor();
await shot(p, '8a-platform-audit');

assert(errors.length === 0, 'console errors: ' + errors.join(' | '));
console.log('OK: platform portal walkthrough passed');
await browser.close();
