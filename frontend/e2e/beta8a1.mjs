// Walkthrough of Phase 8a.1 (beta invites and feedback) against a running stack with invite-only sign-up (the default).
// A Tablyx staff member creates a beta invite for one email on Growth; without an invite the sign-up page says sign-up
// is by invitation; the invite link shows the beta terms and locks the email; the new restaurant is a beta tester
// (badge, plan page note) and sends feedback with the button; the staff member sees it on the home page and in
// Feedback, marks it handled, finds the restaurant with the Beta filter, and sees the invite as used. A second invite
// is withdrawn and its link stops working.
// Needs a platform user that has not set up two-step sign-in yet, given in PLATFORM_EMAIL / PLATFORM_PASSWORD
// (create one with backend/scripts/create_platform_admin.py; the support role is enough).
// Usage: PLATFORM_EMAIL=... PLATFORM_PASSWORD=... node e2e/beta8a1.mjs [baseUrl] [ownerEmail] [ownerPassword] [screenshotDir]
import { createHmac } from 'node:crypto';
import { createRequire } from 'node:module';
const { chromium } = createRequire(import.meta.url)('playwright');

const [base = 'http://localhost:4200', , , shots = ''] = process.argv.slice(2);
const PLATFORM_EMAIL = process.env.PLATFORM_EMAIL;
const PLATFORM_PASSWORD = process.env.PLATFORM_PASSWORD;
if (!PLATFORM_EMAIL || !PLATFORM_PASSWORD) { console.error('Set PLATFORM_EMAIL and PLATFORM_PASSWORD'); process.exit(2); }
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
const testerEmail = `beta-${run}@example.com`;
const staffCtx = await browser.newContext({ viewport: { width: 1360, height: 900 }, deviceScaleFactor: scale });
const p = watch(await staffCtx.newPage());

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

step('Beta invites: create one for a single email on Growth; the link is shown once');
await p.getByRole('link', { name: 'Beta invites' }).click();
await p.getByRole('heading', { name: 'Beta invites' }).waitFor();
await p.getByTestId('new-invite').click();
await p.getByLabel('Email (optional)').fill(testerEmail);
await p.getByLabel('Plan').selectOption('growth');
await p.getByLabel('Note (optional)').fill('e2e walkthrough tester');
await shot(p, '8a1-new-invite');
await p.getByRole('button', { name: 'Create link' }).click();
const link = await p.getByTestId('invite-link').inputValue();
assert(link.includes('/admin/register?invite='), 'invite link: ' + link);
await shot(p, '8a1-invite-link');
await p.getByRole('button', { name: 'Done' }).click();
await p.locator('[data-testid=invites] tbody tr').filter({ hasText: testerEmail }).getByText('pending').waitFor();

step('A second invite, withdrawn: its link stops working');
await p.getByTestId('new-invite').click();
await p.getByRole('button', { name: 'Create link' }).click();
const withdrawn = await p.getByTestId('invite-link').inputValue();
await p.getByRole('button', { name: 'Done' }).click();
await p.locator('[data-testid=invites] tbody tr').filter({ hasText: 'Anyone with the link' }).first().getByRole('button', { name: 'Withdraw' }).click();
await p.getByRole('dialog').getByRole('textbox').fill('e2e walkthrough: not needed');
await p.getByRole('dialog').getByRole('button', { name: 'Withdraw' }).click();
await p.locator('[data-testid=invites] tbody tr').filter({ hasText: 'Anyone with the link' }).first().getByText('revoked').waitFor();

const guest = await browser.newContext({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: scale });
const g = watch(await guest.newPage());
step('Sign-up without an invite: by invitation only');
await g.goto(`${base}/admin/register`);
await g.getByTestId('invite-only').waitFor();
await shot(g, '8a1-invite-only');
await g.goto(withdrawn);
await g.getByTestId('invite-only').getByText('not valid').waitFor();

step('The invite link: beta terms, email filled in and locked; the account is created');
await g.goto(link);
await g.getByTestId('beta-terms').getByText('Growth').waitFor();
assert(await g.getByLabel('Email').inputValue() === testerEmail, 'email filled in');
assert(await g.getByLabel('Email').getAttribute('readonly') !== null, 'email locked');
await g.getByLabel('Company name').fill(`Beta Bistro ${run} Inc.`);
await g.getByLabel('Restaurant name').fill('Beta Bistro');
await g.getByLabel('Location name').fill('Main');
await g.getByLabel('First name').fill('Bea');
await g.getByLabel('Last name').fill('Tester');
await g.getByLabel('Password').fill('beta-password-123');
await shot(g, '8a1-register');
await g.getByRole('button', { name: 'Create account' }).click();
await g.waitForURL(/\/admin(\/)?$/);

step('Beta tester: plan page note, feedback button sends to Tablyx');
await g.goto(`${base}/admin/plan`);
await g.getByTestId('current-plan').getByText('Growth').waitFor();
await g.getByTestId('beta-note').waitFor();
await g.getByTestId('feedback-button').click();
await g.getByTestId('feedback-message').fill('The menu builder could use drag and drop.');
await shot(g, '8a1-feedback');
await g.getByTestId('feedback-send').click();
await g.getByText('Your feedback was sent').waitFor();

step('Platform: feedback count, Feedback page, mark handled');
await p.getByRole('link', { name: 'Home' }).click();
await p.getByRole('heading', { name: /^Welcome/ }).waitFor();
assert(Number(await p.getByTestId('feedback-count').textContent()) >= 1, 'open feedback counted');
await p.getByRole('link', { name: 'Feedback' }).first().click();
const item = p.locator('[data-testid=feedback] .list-group-item').filter({ hasText: 'drag and drop' });
await item.waitFor();
await shot(p, '8a1-platform-feedback');
await item.getByRole('button', { name: 'Mark handled' }).click();
await item.waitFor({ state: 'detached' });

step('Restaurants: the Beta filter finds the tester; its page shows the badge and the feedback');
await p.getByRole('link', { name: 'Restaurants' }).first().click();
await p.getByLabel('Beta').check();
const row = p.locator('[data-testid=tenants] tbody tr').filter({ hasText: `Beta Bistro ${run} Inc.` });
await row.waitFor();
await row.click();
await p.getByTestId('beta-badge').waitFor();
await p.getByTestId('tenant-feedback').getByText('drag and drop').waitFor();
await shot(p, '8a1-platform-tenant');

step('Beta invites: the invite is used, linked to the new restaurant');
await p.getByRole('link', { name: 'Beta invites' }).click();
await p.locator('[data-testid=invites] tbody tr').filter({ hasText: testerEmail }).getByText(`Beta Bistro ${run} Inc.`).waitFor();

assert(errors.length === 0, 'browser errors: ' + errors.join(' | '));
await browser.close();
console.log('beta 8a.1 walkthrough passed');
