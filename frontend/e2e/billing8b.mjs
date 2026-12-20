// Walkthrough of Phase 8b (trials, read-only accounts and billing by hand) against a running stack without Stripe keys.
// A Tablyx staff member sets up a restaurant: the owner sees "Free trial: 14 days left" and a Billing page that says to
// pay by e-transfer. The trial is then ended in the database (DATABASE_URL, the schema owner): the owner sees the
// read-only banner and message. The staff member finds the restaurant with the Read-only filter, records an e-transfer
// payment on its Billing card (an invoice with 13% HST, marked paid), sees it on the Invoices page and the home counts;
// the owner's banner is gone and the paid invoice is on their Billing page.
// Needs a platform user with billing rights (owner or billing role) that has not set up two-step sign-in, given in
// PLATFORM_EMAIL / PLATFORM_PASSWORD, and the onboarding needs the owner role.
// Usage: PLATFORM_EMAIL=... PLATFORM_PASSWORD=... DATABASE_URL=postgresql://... node e2e/billing8b.mjs [baseUrl] [, , screenshotDir]
import { execFileSync } from 'node:child_process';
import { createHmac } from 'node:crypto';
import { createRequire } from 'node:module';
const { chromium } = createRequire(import.meta.url)('playwright');

const [base = 'http://localhost:4200', , , shots = ''] = process.argv.slice(2);
const { PLATFORM_EMAIL, PLATFORM_PASSWORD, DATABASE_URL } = process.env;
if (!PLATFORM_EMAIL || !PLATFORM_PASSWORD || !DATABASE_URL) { console.error('Set PLATFORM_EMAIL, PLATFORM_PASSWORD and DATABASE_URL'); process.exit(2); }
const scale = Number(process.env.SHOT_SCALE ?? 1);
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
function watch(p) {
  p.on('pageerror', (e) => errors.push(e.message));
  p.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource|stripe/i.test(m.text())) errors.push(m.text()); });
  return p;
}
const assert = (ok, what) => { if (!ok) throw new Error(what); };
const sql = (q) => execFileSync('psql', [DATABASE_URL, '-v', 'ON_ERROR_STOP=1', '-qtAc', q], { encoding: 'utf8' }).trim();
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

const run = Date.now().toString(36);
const name = `Trial Bistro ${run}`;
const ownerEmail = `trial-${run}@example.com`;
const p = watch(await (await browser.newContext({ viewport: { width: 1360, height: 900 }, deviceScaleFactor: scale })).newPage());

step('Platform staff sign in (first time: authenticator setup)');
await p.goto(`${base}/platform/login`);
await p.getByLabel('Email').fill(PLATFORM_EMAIL);
await p.getByLabel('Password').fill(PLATFORM_PASSWORD);
await p.getByRole('button', { name: 'Continue' }).click();
await p.getByRole('heading', { name: 'Set up two-step sign-in' }).waitFor();
const secret = (await p.getByTestId('totp-secret').textContent()).trim();
await p.getByLabel('Code from the app').fill(totp(secret));
await p.getByRole('button', { name: 'Confirm' }).click();
await p.getByRole('button', { name: 'I have saved them' }).click();
await p.getByRole('heading', { name: /^Welcome/ }).waitFor();
await p.getByTestId('billing-counts').waitFor();

step('Set up a restaurant (Ontario, Growth): it starts a 14-day trial');
await p.getByRole('link', { name: 'Set up a restaurant' }).click();
await p.getByLabel('Company name').fill(`${name} Inc.`);
await p.getByLabel('Restaurant name').fill(name);
await p.getByLabel('First location').fill('Main');
await p.getByLabel('Province').selectOption('ON');
await p.getByLabel('Owner first name').fill('Tara');
await p.getByLabel('Owner email').fill(ownerEmail);
await p.getByLabel('Plan').selectOption('growth');
await p.getByLabel(/^Reason/).fill('e2e walkthrough: billing check');
await p.getByRole('button', { name: 'Create restaurant' }).click();
const temp = (await p.getByTestId('temp-password').textContent()).trim();

step('The owner sees the trial banner and the Billing page (pay by e-transfer: Stripe is not set up)');
const o = watch(await (await browser.newContext({ viewport: { width: 1360, height: 900 }, deviceScaleFactor: scale })).newPage());
await o.goto(`${base}/admin/login`);
await o.getByLabel('Email').fill(ownerEmail);
await o.getByLabel('Password').fill(temp);
await o.getByRole('button', { name: 'Sign in' }).click();
await o.getByRole('heading', { name: 'Today' }).waitFor();
const banner = o.getByTestId('billing-banner');
await banner.getByText('Free trial: 14 days left.').waitFor();
assert(await banner.getAttribute('data-state') === 'trialing', 'trial banner');
await shot(o, '8b-admin-trial-banner');
await banner.getByTestId('billing-banner-link').click();
await o.getByRole('heading', { name: 'Billing' }).waitFor();
await o.getByTestId('trial-days').getByText('14 days left').waitFor();
await o.getByTestId('pay-by-etransfer').waitFor();
await o.getByTestId('monthly').getByText('$169.00').waitFor();
await o.getByText('+ HST 13%: $21.97').waitFor();
await o.getByTestId('no-invoices').waitFor();
await shot(o, '8b-admin-billing-trial');

step('The trial ends: the account is read-only');
const tid = sql(`SELECT id FROM tenants WHERE name = '${name} Inc.'`);
assert(/^[0-9a-f-]{36}$/.test(tid), 'tenant id: ' + tid);
sql(`UPDATE tenant_subscriptions SET trial_ends_at = now() - interval '1 minute' WHERE tenant_id = '${tid}'`);
await o.reload();
await o.getByTestId('read-only-message').getByText('Your free trial has ended').waitFor();
assert(await o.getByTestId('billing-banner').getAttribute('data-state') === 'read_only', 'read-only banner');
await o.getByTestId('billing-banner').getByText('Open orders can still be finished').waitFor();
await shot(o, '8b-admin-read-only');
await o.getByRole('link', { name: 'Reports' }).click();  // reports still work
await o.getByRole('heading', { name: 'Reports' }).waitFor();

step('Platform: the Read-only filter finds it; record an e-transfer payment');
await p.locator('aside').getByRole('link', { name: 'Restaurants' }).click();
await p.getByTestId('billing-filter').selectOption('read_only');
const row = p.locator('[data-testid=tenants] tbody tr').filter({ hasText: name });
await row.locator('[data-billing=read_only]').waitFor();
await row.getByText('Read-only').first().waitFor();
await row.getByRole('link', { name }).click();
const card = p.getByTestId('tenant-billing');
await card.getByTestId('billing-message').getByText('Your free trial has ended').waitFor();
await shot(p, '8b-platform-tenant-read-only');
await card.locator('[data-action=record-payment]').click();
await p.getByTestId('pay-reference').fill('INTERAC CA1b2C3d');
await shot(p, '8b-platform-record-payment');
await p.getByTestId('invoice-save').click();
await p.getByText('Payment recorded').waitFor();
assert(await card.getAttribute('data-state') === 'active', 'active after payment');
const inv = card.getByTestId('tenant-invoices').locator('li').first();
await inv.getByText('paid', { exact: true }).waitFor();
await inv.getByText('$190.97').waitFor();  // 169.00 + 13% HST
const number = await inv.getAttribute('data-invoice');
assert(/^TBX-\d{6}$/.test(number ?? ''), 'invoice number ' + number);
await p.locator('aside').getByRole('link', { name: 'Restaurants' }).click();
await p.locator('[data-testid=tenants] tbody tr').filter({ hasText: name }).getByRole('link', { name }).click();
await p.locator('[data-testid=tenant-audit]').getByText('billing.marked_paid').waitFor();
await shot(p, '8b-platform-tenant-paid');

step('Platform Invoices page lists it');
await p.getByRole('link', { name: 'Invoices' }).click();
await p.locator(`[data-testid=platform-invoices] tr[data-invoice="${number}"]`).getByText('etransfer').waitFor();
await shot(p, '8b-platform-invoices');

step('The owner is active again: no banner, the paid invoice on the Billing page');
await o.goto(`${base}/admin/billing`);
await o.locator(`[data-testid=invoices] tr[data-invoice="${number}"]`).getByText('paid', { exact: true }).waitFor();
assert(await o.getByTestId('billing-state').getAttribute('data-state') === 'active', 'owner sees active');
assert(await o.getByTestId('billing-banner').count() === 0, 'no banner');
await shot(o, '8b-admin-billing-paid');

assert(errors.length === 0, 'browser errors: ' + errors.join(' | '));
console.log('Billing walkthrough passed');
await browser.close();
