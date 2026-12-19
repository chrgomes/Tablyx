// End-to-end walkthrough (Phases 1-3) against a running stack (API + `ng serve`).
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
page.on('dialog', (d) => d.accept());
// A second/third browser registered as a kitchen display / pickup board (its own device cookie).
async function screen(roleLabel, name, path) {
  const c = await browser.newContext({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: Number(process.env.SHOT_SCALE ?? 1) });
  const p = await c.newPage();
  p.on('pageerror', (e) => errors.push(String(e)));
  await p.goto(`${base}/admin/login`);
  await p.getByLabel('Email').fill(email);
  await p.getByLabel('Password').fill(password);
  await p.getByRole('button', { name: 'Sign in' }).click();
  await p.getByRole('link', { name: 'Devices' }).click();
  await p.getByRole('button', { name: 'Register this device' }).click();
  await p.getByRole('dialog').getByRole('button', { name: new RegExp(roleLabel) }).click();
  await p.getByLabel('Name', { exact: true }).fill(name);
  await p.getByRole('button', { name: 'Register', exact: true }).click();
  await p.getByText('This browser is registered').waitFor();
  await p.goto(`${base}${path}`);
  return p;
}
const shotOf = async (p, name) => { if (!shots) return; await p.waitForTimeout(500); await p.screenshot({ path: `${shots}/${name}.png` }); };
const ticketFor = (p, num) => p.locator('[data-test=ticket]').filter({ has: p.locator('.card-header .fs-4.fw-bold', { hasText: new RegExp(`^#${num}\\b`) }) });
process.on('uncaughtException', async (e) => {
  console.error('FAILED:', e.message.split('\n').slice(0, 3).join(' | '));
  if (shots) {
    await page.screenshot({ path: `${shots}/failure.png` }).catch(() => undefined);
    let n = 0;  // the other screens (kitchen display, board) too
    for (const c of browser.contexts()) for (const p of c.pages()) if (p !== page) await p.screenshot({ path: `${shots}/failure-${++n}.png` }).catch(() => undefined);
  }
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

step('admin: kitchen stations, routing and a cloud printer');
await page.getByRole('link', { name: 'Kitchen & printers' }).click();
await page.locator('td', { hasText: 'Fryer' }).first().waitFor();
await snap('03a-admin-kitchen-stations');
await page.locator('[data-test=tab-routing]').click();
const mainsRoute = page.locator('[data-test="route-Mains"]');
await mainsRoute.waitFor();
const grillId = await mainsRoute.inputValue();
if (!(await mainsRoute.locator(`option[value="${grillId}"]`).innerText()).includes('Grill')) throw new Error('Mains should be routed to the Grill');
await page.getByRole('button', { name: /Mains/ }).click();
await page.locator('tr', { hasText: 'Fish & Chips' }).waitFor();
await snap('03b-admin-kitchen-routing');
await page.locator('[data-test=tab-printers]').click();
await page.locator('[data-test=add-printer]').click();
await page.getByLabel('Name', { exact: true }).fill('E2E pass printer');
await page.getByRole('dialog').getByRole('button', { name: 'Add' }).click();
await page.locator('[data-test=printer-setup]').getByText('/api/v1/print/star').waitFor();
await snap('03c-admin-printer-setup');
await page.getByRole('button', { name: 'Done' }).click();
const printerRow = page.locator('tr', { hasText: 'E2E pass printer' });
await printerRow.getByText('Never connected').waitFor();
await printerRow.getByRole('button', { name: 'Delete' }).click();
await printerRow.waitFor({ state: 'detached' });

step('register this browser as a terminal');
await page.getByRole('link', { name: 'Devices' }).click();
const already = await page.getByText('This browser is registered').isVisible().catch(() => false);
if (!already) {
  await page.getByRole('button', { name: 'Register this device' }).click();
  await page.getByLabel('Name', { exact: true }).fill('Front counter iPad');
  await page.getByRole('button', { name: 'Register', exact: true }).click();
  await page.getByText('This browser is registered').waitFor();
}

step('register a kitchen display, an expo display and a pickup board (separate browsers)');
const kds = await screen('Kitchen display', 'Line screen', '/kds');
await kds.getByRole('button', { name: /Tap to start/ }).click();
if (await kds.locator('[data-test=expo-tab]').count()) throw new Error('a line screen must not offer the expo view');
const expo = await screen('Expo display', 'Pass', '/expo');
await expo.getByRole('button', { name: /Tap to start/ }).click();
await expo.locator('[data-test=expo-label]').waitFor();
if (await expo.locator('[data-test=split-tab]').count()) throw new Error('the expo screen has no station tabs');
const board = await screen('Pickup board', 'Front window', '/board');
await board.getByText('Ready for pickup').waitFor();

step('admin: a USB / Bluetooth printer attached to the kitchen display');
await page.getByRole('link', { name: 'Kitchen & printers' }).click();
await page.locator('[data-test=tab-printers]').click();
await page.locator('[data-test=add-printer]').click();
await page.getByLabel('Name', { exact: true }).fill('E2E USB printer');
await page.getByLabel('Connection').selectOption('terminal');
// earlier runs leave other screens named "Line screen": pick this browser's own device
const kdsDeviceId = (await (await kds.context().request.get(`${base}/api/v1/kds/config`)).json()).device_id;
const relaySelect = page.getByLabel('Plugged into / paired with');
await relaySelect.locator(`option[data-device-id="${kdsDeviceId}"]`).waitFor({ state: 'attached' });
await relaySelect.selectOption({ index: await relaySelect.evaluate((el, id) => [...el.options].findIndex((o) => o.dataset.deviceId === id), kdsDeviceId) });
await page.getByLabel('Printer language').selectOption('starprnt');
await snap('03d-admin-terminal-printer');
await page.getByRole('dialog').getByRole('button', { name: 'Add' }).click();
await page.locator('[data-test=printer-setup]').getByText('Line screen').waitFor();
await page.getByRole('button', { name: 'Done' }).click();
const usbRow = page.locator('tr', { hasText: 'E2E USB printer' });
await usbRow.getByText('via Line screen · StarPRNT').waitFor();
await usbRow.getByRole('button', { name: 'Test print' }).click();
await usbRow.locator('td', { hasText: /^1$/ }).waitFor(); // one job queued for the terminal
await kds.reload();
await kds.locator('[data-test=printer-relay]').click();
const relayDlg = kds.getByRole('dialog');
await relayDlg.getByText('E2E USB printer').waitFor();
await relayDlg.getByText('Not connected').waitFor();
await relayDlg.getByRole('button', { name: 'USB' }).waitFor(); // WebUSB is offered in Chromium
await shotOf(kds, '03e-kds-printer-relay');
await relayDlg.getByRole('button', { name: 'Close', exact: true }).last().click();
await usbRow.getByRole('button', { name: 'Delete' }).click();
await usbRow.waitFor({ state: 'detached' });
await kds.reload();
await kds.getByRole('button', { name: /Tap to start/ }).click();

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
const dineNum = (await page.locator('aside.ticket').innerText()).match(/#(\d+)/)[1];

step(`kitchen display shows #${dineNum}: burger on the Grill, coffee at the Bar, lager not sent`);
await ticketFor(kds, dineNum).filter({ hasText: 'Grill' }).getByText('Ember Burger').waitFor();
await ticketFor(kds, dineNum).filter({ hasText: 'Bar' }).getByText('Coffee').waitFor();
if (await ticketFor(kds, dineNum).filter({ hasText: 'House Lager' }).count()) throw new Error('lager should not go to the kitchen');
await ticketFor(kds, dineNum).filter({ hasText: 'Grill' }).getByText('no pickles').waitFor();
await page.locator('[data-test=kitchen-status]', { hasText: 'In kitchen' }).waitFor();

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
await dlg.locator('[data-test=cash-due]').getByText('$20.75').waitFor();  // no pennies: 20.73 in cash is 20.75
await dlg.locator('[data-test=change]').getByText('$4.25').waitFor();
await dlg.getByRole('button', { name: 'Take cash' }).click();
await dlg.locator('[data-test=change-due]').getByText('$4.25').waitFor();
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
for (const t of ['Tip', 'Cash tendered', 'Cash rounding', '1 of 2']) await receipt.getByText(t).first().waitFor();
await snap('09-receipt');

step('the paid order is closed and the table is free again');
await page.getByRole('link', { name: /Floor/ }).click();
await table('3', ':not(.btn-primary)').waitFor();

step('takeout: fish & chips and a butter tart, sent as a rush');
await page.getByRole('link', { name: /Takeout/ }).click();
await page.getByRole('button', { name: /Mains/ }).click();
await page.locator('.prod', { hasText: 'Fish & Chips' }).click();
await page.locator('.line', { hasText: 'Fish & Chips' }).waitFor();
await page.getByRole('button', { name: /Desserts/ }).click();
await page.locator('.prod', { hasText: 'Butter Tart' }).click();
await page.locator('.line', { hasText: 'Butter Tart' }).waitFor();
await page.getByRole('button', { name: 'Rush' }).click();
await page.locator('[data-test=send]').click();
await page.getByText('Sent to kitchen as a rush').waitFor();
const toGo = (await page.locator('aside.ticket').innerText()).match(/#(\d+)/)[1];

step(`#${toGo} is a rush on the Fryer and Pastry screens and "Preparing" on the board`);
await ticketFor(kds, toGo).first().getByText('RUSH').waitFor();
if ((await ticketFor(kds, toGo).count()) !== 2) throw new Error('expected a Fryer and a Pastry ticket');
await kds.locator('[data-test=ticket]').first().filter({ hasText: `#${toGo}` }).waitFor(); // rush tickets come first
await board.locator('[data-test=preparing]').getByText(toGo, { exact: true }).waitFor();
await shotOf(kds, '10a-kds');
await shotOf(board, '10b-board-preparing');

step(`expo: #${toGo} as one order across Fryer and Pastry`);
const expoFor = (num) => expo.locator('[data-test=expo-order]').filter({ has: expo.locator('.card-header .fs-4.fw-bold', { hasText: new RegExp(`^#${num}\\b`) }) });
await expoFor(toGo).getByText('RUSH').waitFor();
if ((await expoFor(toGo).locator('[data-test=expo-station]').count()) !== 2) throw new Error('expo should show both stations');
await expoFor(toGo).getByText('0/2 stations', { exact: false }).waitFor();
if (!(await expoFor(toGo).locator('[data-test=expo-handover]').isDisabled())) throw new Error('hand-over must wait until ready');
await expo.keyboard.press('1');  // bump bar on the expo screen: Enter on an order that is not ready only warns
await expo.locator('[data-test=expo-order].selected').waitFor();
await expo.keyboard.press('Enter');
await expo.getByText('is not ready', { exact: false }).first().waitFor();
await shotOf(expo, '10a2-expo');

step('bump bar: number key selects, Space ticks an item, keys can be reassigned');
kds.on('dialog', (d) => d.accept());
await kds.keyboard.press('1');
const selTicket = kds.locator('[data-test=ticket].selected');
await selTicket.waitFor();
if (!(await selTicket.innerText()).includes(`#${toGo}`)) throw new Error('key 1 should select the rush ticket first');
await kds.keyboard.press('Space');
await selTicket.locator('li.ready.selected').waitFor();
await shotOf(kds, '10a3-kds-keyboard');
await kds.keyboard.press('Space');
await selTicket.locator('li.ready').waitFor({ state: 'detached' });
await kds.locator('[data-test=bump-settings]').click();
await kds.locator('[data-test=assign-bump]').click();
await kds.locator('[data-test=bump-listening]').waitFor();
await kds.keyboard.press('KeyB');
await kds.locator('[data-test=bump-keys] tr', { hasText: 'Bump the selected ticket' }).getByText('B', { exact: true }).waitFor();
await kds.locator('[data-test=bump-source]').getByText('its own layout').waitFor();
await kds.locator('[data-test=bump-apply-all]').click();  // confirm dialog is accepted
await kds.locator('[data-test=bump-source]').getByText('layout shared by all kitchen screens').waitFor();
await shotOf(kds, '10a4-kds-keys');
await kds.getByRole('dialog').getByRole('button', { name: 'Done', exact: true }).click();

step('split screen: Fryer | Pastry in equal halves; Switch moves the bump bar between them');
await kds.locator('[data-test=split-tab]').click();
const splitDlg = kds.getByRole('dialog');
await splitDlg.getByLabel('Fryer', { exact: true }).check();
await splitDlg.getByLabel('Pastry', { exact: true }).check();
await splitDlg.locator('[data-test=split-save]').click();
const panes = kds.locator('[data-test=split-pane]');
await panes.nth(1).waitFor();
if ((await panes.count()) !== 2) throw new Error('expected two sections');
const [w1, w2] = [(await panes.nth(0).boundingBox()).width, (await panes.nth(1).boundingBox()).width];
if (Math.abs(w1 - w2) > 4) throw new Error(`sections should be even: ${w1} vs ${w2}`);
for (let i = 0; i < 2; i++) await panes.nth(i).locator('[data-test=ticket]', { hasText: `#${toGo}` }).waitFor();
await panes.nth(0).locator('[data-test=controlling]').waitFor();
await kds.keyboard.press('1');
await panes.nth(0).locator('[data-test=ticket].selected').waitFor();
await kds.keyboard.press('KeyX');  // the Switch key: the bump bar moves to Pastry
await panes.nth(1).locator('[data-test=controlling]').waitFor();
await panes.nth(1).locator('[data-test=ticket].selected', { hasText: 'Butter Tart' }).waitFor();
await shotOf(kds, '10a5-kds-split');
await kds.locator('[data-test=switch-pane]').click();  // and the on-screen button moves it back
await panes.nth(0).locator('[data-test=controlling]').waitFor();
await kds.getByRole('button', { name: /^All/ }).click();

step('cook ticks the fish, bumps both tickets; recall one and bump again');
await ticketFor(kds, toGo).locator('li', { hasText: 'Fish & Chips' }).click();
await ticketFor(kds, toGo).locator('li.ready', { hasText: 'Fish & Chips' }).waitFor();
for (let i = 0; i < 2; i++) await ticketFor(kds, toGo).first().locator('[data-test=bump]').click().then(() => kds.waitForTimeout(300));
await ticketFor(kds, toGo).first().waitFor({ state: 'detached' });
await kds.locator('[data-test=recall-view]').click();
await ticketFor(kds, toGo).filter({ hasText: 'Butter Tart' }).locator('[data-test=recall]').click();
await kds.getByRole('button', { name: /^Open/ }).click();
await ticketFor(kds, toGo).getByText('RECALLED').waitFor();
await ticketFor(kds, toGo).locator('[data-test=reprint]').click();  // line screens answer on the ticket, never with a popup
await ticketFor(kds, toGo).locator('[data-test=reprint].btn-success, [data-test=reprint].btn-danger').waitFor();
if (await kds.locator('.toast').count()) throw new Error('line kitchen screens must not show popups');
await ticketFor(kds, toGo).locator('[data-test=bump]').click();
await ticketFor(kds, toGo).waitFor({ state: 'detached' });

step(`#${toGo} is ready: on the board and on the POS`);
await board.locator('[data-test=ready]').getByText(toGo, { exact: true }).waitFor();
await shotOf(board, '10c-board-ready');
await page.locator('[data-test=kitchen-status]', { hasText: 'Ready' }).waitFor();
await page.locator('[data-test=ready-button]').waitFor();
await snap('10d-pos-ready');

step('customer collects it: picked up, gone from the board');
await page.locator('[data-test=picked-up]').click();
await page.locator('[data-test=kitchen-status]', { hasText: 'Picked up' }).waitFor();
await board.locator('[data-test=ready]').getByText(toGo, { exact: true }).waitFor({ state: 'detached' });

step(`expo: #${toGo} is in the "Handed over" list`);
await expo.locator('[data-test=recall-view]').click();
await expoFor(toGo).locator('[data-test=expo-undo]').waitFor();
await expo.getByRole('button', { name: /^Open/ }).click();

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

step('back office: the shared bump bar layout, reset for every screen');
await page.goto(`${base}/admin/kitchen`);
await page.locator('[data-test=tab-settings]').click();
await page.locator('[data-test=bump-layout]').getByText('set by Line screen', { exact: false }).waitFor();
await page.getByRole('button', { name: 'Reset every screen to the default layout' }).click();
await page.locator('[data-test=bump-layout]').getByText('default layout').first().waitFor();
await kds.locator('[data-test=bump-settings]').click();  // the running kitchen screen follows, without a reload
await kds.locator('[data-test=bump-source]').getByText('default layout').waitFor();
await kds.getByRole('dialog').getByRole('button', { name: 'Done', exact: true }).click();

step('back office: kitchen performance');
await page.getByRole('link', { name: 'Kitchen performance' }).click();
const done = Number(await page.locator('[data-test=perf-tickets]').innerText());
if (done < 2) throw new Error(`expected completed tickets, got ${done}`);
await snap('12-admin-kitchen-performance');

await browser.close();
const real = errors.filter((e) => !/Failed to load resource: the server responded with a status of (401|403|409)/.test(e));
if (real.length) { console.error('Console errors:\n' + real.join('\n')); process.exit(1); }
console.log('Smoke test passed');
