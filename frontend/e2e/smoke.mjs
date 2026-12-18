// End-to-end smoke test of the Phase 1 flow against a running stack (API + `ng serve`).
// Usage: node e2e/smoke.mjs [baseUrl] [ownerEmail] [ownerPassword] [screenshotDir]
// Expects the demo data from backend/scripts/seed_demo.py (staff PINs 2222 server, 1111 manager).
import { createRequire } from 'node:module';
// Uses the project's playwright if installed, else a global one (NODE_PATH=$(npm root -g)).
const { chromium } = createRequire(import.meta.url)('playwright');

const [base = 'http://localhost:4200', email = 'owner@example.com', password = 'demo-password-123', shots = ''] = process.argv.slice(2);
const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: { width: 1180, height: 820 }, deviceScaleFactor: Number(process.env.SHOT_SCALE ?? 1), hasTouch: true });
const page = await ctx.newPage();
const errors = [];
page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
page.on('pageerror', (e) => errors.push(String(e)));
const snap = async (name) => { if (!shots) return; await page.waitForTimeout(400); await page.screenshot({ path: `${shots}/${name}.png` }); };
const step = (s) => console.log('•', s);
// A floor-plan table button, matched on its label element (the button's full text runs label and details together).
const table = (label, cls = '') => page.locator(`button.tbl${cls}`).filter({ has: page.locator('div.fw-bold', { hasText: new RegExp(`^${label}$`) }) });
process.on('uncaughtException', async (e) => {
  console.error('FAILED:', e.message.split('\n')[0]);
  if (shots) await page.screenshot({ path: `${shots}/failure.png` }).catch(() => undefined);
  await browser.close();
  process.exit(1);
});

step('owner signs in');
await page.goto(`${base}/admin/login`);
await page.getByLabel('Email').fill(email);
await page.getByLabel('Password').fill(password);
await page.getByRole('button', { name: 'Sign in' }).click();
await page.getByText('Set up King Street').waitFor();
await snap('01-admin-overview');

for (const [link, marker] of [['Products', 'Ember Burger'], ['Menus', 'All Day'], ['Modifiers', 'Doneness'],
  ['Floor & tables', 'Dining room'], ['Employees', 'Sophie'], ['Roles', 'Manager'], ['Locations & taxes', 'HST'], ['Audit log', 'auth.login']]) {
  step(`admin page: ${link}`);
  await page.getByRole('link', { name: link }).click();
  await page.getByText(marker, { exact: false }).first().waitFor();
  if (link === 'Products' || link === 'Floor & tables') await snap(`02-${link.replace(/\W+/g, '-').toLowerCase()}`);
}

step('register this browser as a terminal');
await page.getByRole('link', { name: 'Devices' }).click();
const already = await page.getByText('This browser is registered').isVisible().catch(() => false);
if (!already) {
  await page.getByRole('button', { name: 'Register this device' }).click();
  await page.getByLabel('Terminal name').fill('Front counter iPad');
  await page.getByRole('button', { name: 'Register', exact: true }).click();
  await page.getByText('This browser is registered').waitFor();
}

step('server unlocks POS with PIN');
await page.goto(`${base}/pos`);
await page.getByText('Enter your PIN').waitFor();
await snap('03-pos-pin');
for (const d of '2222') await page.getByRole('button', { name: d, exact: true }).click();
await page.getByRole('button', { name: 'Enter' }).click();
await page.getByText('Dining room').waitFor();
await snap('04-pos-floor');

step('seat table 3 with 2 guests');
await table('3').click();
await page.getByRole('dialog').getByRole('button', { name: '2', exact: true }).click();
await page.getByText('Table 3').first().waitFor();

step('add a customised burger');
await page.getByRole('button', { name: /Mains/ }).click();
await page.locator('.prod', { hasText: 'Ember Burger' }).click();
await page.getByRole('button', { name: 'Medium rare' }).click();
await page.getByRole('button', { name: /Sweet potato fries/ }).click();
await page.getByRole('button', { name: /Bacon/ }).click();
await page.getByLabel('Note for kitchen').fill('no pickles');
await snap('05-pos-customise');
await page.getByRole('button', { name: /^Add · / }).click();
await page.locator('.line', { hasText: 'Ember Burger' }).waitFor();

step('add drinks: a large coffee and a lager');
await page.getByRole('button', { name: /Drinks/ }).click();
await page.locator('.prod', { hasText: 'Coffee' }).click();
await page.getByRole('button', { name: /Large/ }).click();
await page.getByRole('button', { name: /^Add · / }).click();
await page.locator('.prod', { hasText: 'House Lager' }).click();
await page.locator('.line', { hasText: 'House Lager' }).waitFor();

step('send to kitchen');
await page.getByRole('button', { name: /Send \(3\)/ }).click();
await page.getByText('Sent to kitchen').waitFor();

step('discount needs manager approval');
await page.getByRole('button', { name: /Discount/ }).click();
await page.getByRole('button', { name: '10%' }).click();
await page.getByLabel('Reason').fill('Regular guest');
await page.getByRole('button', { name: 'Apply' }).click();
await page.getByText('Manager approval').waitFor();
for (const d of '1111') await page.getByRole('dialog').getByRole('button', { name: d, exact: true }).click();
await page.getByRole('dialog').getByRole('button', { name: 'Enter' }).click();
await page.getByText('Regular guest').waitFor();
await snap('06-pos-order');

const total = await page.locator('.totals .fs-5 span').last().innerText();
step(`order total ${total}`);
// burger 18.95 + 2.00 + 2.50 = 23.45; coffee L 3.50; lager 8.50 => 35.45; -10% = 3.55 (3.545 half-up) => 31.90; HST 13% = 4.147 => 4.15; total 36.05
if (!total.includes('36.05')) throw new Error(`unexpected total ${total}`);

step('card payments explain why they are unavailable; split the bill two ways');
await page.locator('[data-test=pay]').click();
const dlg = page.getByRole('dialog');
await dlg.locator('[data-test=balance]').getByText('$36.05').waitFor();
await dlg.getByRole('button', { name: 'Split 2 ways' }).click();
await dlg.getByRole('button', { name: /1 of 2/ }).click();

step('guest 1: 15% tip, pays cash with a $25 bill');
await dlg.getByRole('button', { name: /15%/ }).click();
await dlg.locator('[data-test=charge]').getByText('$20.73').waitFor(); // 18.03 + 15% (2.70)
const cardBtn = dlg.getByRole('button', { name: /Card/ });
if (!(await cardBtn.isDisabled())) throw new Error('card should be unavailable without a Stripe key');
await snap('07-pos-pay-method');
await dlg.getByRole('button', { name: /Cash/ }).click();
await dlg.getByRole('button', { name: '$25.00' }).click();
await dlg.locator('[data-test=change]').getByText('$4.27').waitFor();
await dlg.getByRole('button', { name: 'Take cash' }).click();
await dlg.locator('[data-test=change-due]').getByText('$4.27').waitFor();
await snap('08-pos-paid-change');

step('guest 2 pays the rest in cash, no tip');
await dlg.getByRole('button', { name: 'Next payment' }).click();
await dlg.locator('[data-test=balance]').getByText('$18.02').waitFor();
await dlg.getByRole('button', { name: 'Pay in full' }).click();
await dlg.getByRole('button', { name: 'No tip' }).click();
await dlg.getByRole('button', { name: /Cash/ }).click();
await dlg.getByRole('button', { name: 'Take cash' }).click();
await dlg.getByText('Paid', { exact: true }).waitFor();

step('print the receipt');
await dlg.getByRole('button', { name: /Receipt/ }).click();
const receipt = page.locator('[data-test=receipt]');
await receipt.getByText('$36.05').first().waitFor();
for (const t of ['Tip', 'Cash tendered', '1 of 2']) await receipt.getByText(t).first().waitFor();
await snap('09-receipt');

step('the paid order is closed and the table is free again');
await page.getByRole('link', { name: /Floor/ }).click();
await table('3', ':not(.btn-primary)').waitFor();

step('lock terminal');
await page.getByRole('button', { name: /Lock/ }).click();
await page.getByText('Enter your PIN').waitFor();

step('back office: transactions and payments setup');
await page.goto(`${base}/admin/transactions`);
await page.locator('tbody tr', { hasText: '1 of 2' }).first().waitFor();
await snap('10-admin-transactions');
await page.getByRole('link', { name: 'Payments' }).click();
await page.locator('[data-test=not-configured]').waitFor();
await snap('11-admin-payments');

await browser.close();
const real = errors.filter((e) => !/Failed to load resource: the server responded with a status of (401|403|409)/.test(e));
if (real.length) { console.error('Console errors:\n' + real.join('\n')); process.exit(1); }
console.log('Smoke test passed');
