// Walkthrough of Phase 8c (support access, usage counts, platform reports) against the demo data.
// The owner grants Tablyx support read-only access for 24 hours. A platform owner (fresh, two-step set up here) sees
// the grant on Support access and the restaurant page, opens the support view in a new tab: a read-only banner, pages
// open, saving is refused. The owner sees each page viewed and ends access; the support tab ends at its next request.
// Usage counts are taken in the database (DATABASE_URL, the schema owner), and the Usage & reports page exports a CSV.
// Usage: PLATFORM_EMAIL=... PLATFORM_PASSWORD=... DATABASE_URL=postgresql://... node e2e/support8c.mjs [baseUrl] [ownerEmail] [ownerPassword] [screenshotDir]
import { execFileSync } from 'node:child_process';
import { createHmac } from 'node:crypto';
import { createRequire } from 'node:module';
const { chromium } = createRequire(import.meta.url)('playwright');

const [base = 'http://localhost:4200', OWNER_EMAIL = 'owner@example.com', OWNER_PASSWORD = 'demo-password-123', shots = ''] = process.argv.slice(2);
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


const ctx = await browser.newContext({ viewport: { width: 1360, height: 900 }, deviceScaleFactor: scale });
const o = watch(await ctx.newPage());

step('Owner signs in: Support access is off; grants read-only access for 24 hours with a note');
await o.goto(`${base}/admin/login`);
await o.getByLabel('Email').fill(OWNER_EMAIL);
await o.getByLabel('Password').fill(OWNER_PASSWORD);
await o.getByRole('button', { name: 'Sign in' }).click();
await o.locator('aside').getByRole('link', { name: /Support access/ }).click();
await o.getByTestId('support-status').getByText('Off').waitFor();
await o.getByText('24 hours').click();
await o.getByLabel('Note for support (optional)').fill('Tax report looks wrong');
await o.getByTestId('grant-access').click();
await o.getByTestId('support-status').getByText('Support access is on').waitFor();
await shot(o, '8c-owner-support-access');

step('Nightly usage counts are taken (run here in the database) for the portal');
sql('SELECT platform_snapshot_usage(current_date)');

step('Platform staff sign in; the restaurant page shows the grant and the usage trend');
const p = watch(await ctx.newPage());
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
await p.locator('aside').getByRole('link', { name: /Support access/ }).click();
const grantRow = p.locator('[data-testid=support-grants] tbody tr').filter({ hasText: 'Tax report looks wrong' });
await grantRow.getByText('Active').waitFor();
await shot(p, '8c-platform-support-grants');
await grantRow.getByRole('link').click();
await p.getByTestId('tenant-support').getByText('Tax report looks wrong').waitFor();
await p.getByTestId('usage-bars').waitFor();
await shot(p, '8c-platform-tenant-support');

step('Open support view: a new tab, read-only banner, pages readable, saving is refused');
const [s] = await Promise.all([ctx.waitForEvent('page'), p.getByTestId('open-support-view').click()]);
watch(s);
await s.getByTestId('support-banner').waitFor();
assert(!(await s.url()).includes('token'), 'token left in the address bar');
await s.locator('aside').getByRole('link', { name: /Products/ }).click();
await s.getByRole('heading', { name: 'Products' }).waitFor();
await s.locator('aside').getByRole('link', { name: /Business/ }).click();
await s.getByLabel('Company name').waitFor();
await s.getByRole('button', { name: 'Save' }).first().click();
await s.getByText(/read-only/i).first().waitFor();
await shot(s, '8c-support-view');
errors.length = 0;  // the refused save is logged by the browser as a failed request

step("The owner sees who looked and what, then ends access");
await o.locator('aside').getByRole('link', { name: /Audit log/ }).click();
await o.locator('aside').getByRole('link', { name: /Support access/ }).click();
const views = o.getByTestId('support-views');
await views.getByText('/products').first().waitFor();
await views.getByRole('cell', { name: 'Products', exact: true }).first().waitFor();
await views.getByText('Opened a support view').first().waitFor();
await shot(o, '8c-owner-support-views');
await o.getByTestId('end-access').click();
await o.getByTestId('support-status').getByText('Off').waitFor();

step('The support tab ends at the next request');
await s.locator('aside').getByRole('link', { name: /Orders/ }).click();
await s.getByTestId('support-ended').waitFor();
errors.length = 0;  // the refused request (401) is logged by the browser

step('Usage & reports: totals, recurring revenue and a CSV export');
await p.locator('aside').getByRole('link', { name: /Usage & reports/ }).click();
await p.getByTestId('mrr-now').waitFor();
await p.getByTestId('report-largest').getByText('Northern Table').first().waitFor();
const [dl] = await Promise.all([p.waitForEvent('download'), p.getByTestId('csv-mrr').click()]);
assert(/tablyx-mrr-.*\.csv$/.test(dl.suggestedFilename()), 'csv name ' + dl.suggestedFilename());
await shot(p, '8c-platform-reports');
await p.locator('aside').getByRole('link', { name: /Audit log/ }).click();
await p.getByText('support.viewed').first().waitFor();

assert(errors.length === 0, 'browser errors: ' + errors.join(' | '));
await browser.close();
console.log('support8c walkthrough passed');
