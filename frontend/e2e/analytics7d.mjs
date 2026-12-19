// Walkthrough of Phase 7d (insights, forecasts, customer analytics) against a running stack.
// The owner opens Insights & forecasts: the insights list, the sales forecast with its back-test (or the "not enough
// history" note on a new account), the staffing forecast by day and hour, and the inventory demand forecast, and
// exports the sales forecast. Then Reports → Customers, and the same pages on a phone-sized screen (no sideways
// scrolling). Nothing is created or changed, so other walkthroughs see the demo as it was.
// Usage: node e2e/analytics7d.mjs [baseUrl] [ownerEmail] [ownerPassword] [screenshotDir]
import { createRequire } from 'node:module';
const { chromium } = createRequire(import.meta.url)('playwright');

const [base = 'http://localhost:4200', email = 'owner@example.com', password = 'demo-password-123', shots = ''] = process.argv.slice(2);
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
  p.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource|stripe/i.test(m.text())) errors.push(m.text()); });
  return p;
}
const assert = (ok, what) => { if (!ok) throw new Error(what); };

const api = (await browser.newContext()).request;  // its own cookies: the page signs in separately
const login = await json(await api.post(`${API}/auth/login`, { data: { email, password } }), 'login');
const auth = { Authorization: `Bearer ${login.access_token}` };
const lid = (await json(await api.get(`${API}/locations`, { headers: auth }), 'locations'))[0].id;
const forecast = await json(await api.get(`${API}/analytics/forecast/sales`, { headers: auth, params: { location_id: lid } }), 'forecast');

async function signIn(ctx) {
  const p = watch(await ctx.newPage());
  await p.goto(`${base}/admin/login`);
  await p.getByLabel('Email').fill(email);
  await p.getByLabel('Password').fill(password);
  await p.getByRole('button', { name: 'Sign in' }).click();
  await p.getByRole('heading', { name: 'Today' }).waitFor();
  return p;
}

const desk = await browser.newContext({ viewport: { width: 1360, height: 900 }, deviceScaleFactor: scale });
const admin = await signIn(desk);

step('Insights & forecasts from the menu: insights explain their data and change nothing');
await admin.getByRole('link', { name: 'Insights & forecasts' }).first().click();
await admin.getByRole('heading', { name: 'Insights & forecasts' }).waitFor();
await admin.getByText('Nothing here changes prices, schedules, purchase orders or settings').waitFor();
await admin.getByTestId('insights').waitFor();
const cards = await admin.locator('[data-insight]').count();
console.log(`  ${cards} insight(s) for King Street`);
for (const c of await admin.locator('[data-insight] p').allTextContents()) assert(c.trim().length > 20, 'an insight without its explanation');
await shot(admin, '7d-insights');

step('Sales forecast: chart and back-test, or the "not enough history" note');
await admin.locator('[data-tab=sales]').click();
await admin.getByTestId('backtest').waitFor();
if (forecast.enough_history) {
  await admin.getByText('Net sales: last 4 weeks and forecast').waitFor();
  await admin.getByText(/each forecast from the days before it was off by/).waitFor();
} else {
  await admin.getByTestId('forecast-note').getByText('Not enough history yet').waitFor();
}
await admin.locator('[data-table=forecast]').waitFor();
assert(await admin.locator('[data-table=forecast] tbody tr').count() === 14, 'fourteen forecast days');
await shot(admin, '7d-sales-forecast');

step('Export the sales forecast as CSV');
const dl = admin.waitForEvent('download');
await admin.getByRole('button', { name: 'CSV' }).click();
const file = await dl;
assert((await file.suggestedFilename()).startsWith('forecast-sales'), 'export file name');

step('Staffing: suggested against scheduled hours, per day and by hour');
await admin.locator('[data-tab=staffing]').click();
await admin.locator('[data-table=staffing]').waitFor();
assert(await admin.locator('[data-table=staffing] tbody tr').count() === 7, 'seven staffing days');
const days = admin.getByRole('group', { name: 'Day' }).locator('button:not([disabled])');
if (await days.count() > 1) { await days.nth(1).click(); await admin.waitForTimeout(400); }
await shot(admin, '7d-staffing');

step('Inventory demand: items to order first, never ordered automatically');
await admin.locator('[data-tab=inventory]').click();
await admin.locator('[data-table=demand]').waitFor();
await admin.getByText('purchase orders are never created automatically').waitFor();
await shot(admin, '7d-inventory-demand');

step('Reports → Customers: new and returning, retention, loyalty, and what is not tracked');
await admin.getByRole('link', { name: 'Reports' }).first().click();
await admin.locator('[data-tab=customers]').click();
await admin.locator('[data-figure=customers]').waitFor();
await admin.locator('[data-figure=completeness]').waitFor();
await admin.locator('[data-figure=satisfaction]').getByText('Not tracked').waitFor();
await admin.locator('[data-table=frequency]').waitFor();
await shot(admin, '7d-customers');

step('Phone-sized screen: insights, forecast and customers without sideways scrolling');
const phone = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: scale, isMobile: true, hasTouch: true });
const m = await signIn(phone);
for (const [path, name] of [['/admin/insights', 'insights'], ['/admin/insights?tab=sales', 'sales'], ['/admin/reports?tab=customers', 'customers']]) {
  await m.goto(`${base}${path}`);
  await m.waitForLoadState('networkidle');
  await m.waitForTimeout(500);
  const wide = await m.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  assert(wide <= 1, `${name}: the page scrolls sideways by ${wide}px on a phone`);
  await shot(m, `7d-phone-${name}`);
}

if (errors.length) throw new Error('Browser errors: ' + errors.join(' | '));
console.log('OK: Phase 7d walkthrough passed');
await browser.close();
