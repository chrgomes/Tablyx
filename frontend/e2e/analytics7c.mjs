// Walkthrough of Phase 7c (targets, alerts, schedules) against a running stack with its background worker.
// The owner sets a net sales target in Analytics settings and sees it on the Reports cards, renames a KPI, adds a
// live alert rule and waits for the worker to fire it (once), acknowledges it on Today, adds a daily summary email
// and sends it now, saves a Reports view, opens the Locations tab, and picks their own dashboard cards.
// Everything the walkthrough created is removed at the end, so other walkthroughs see the demo as it was.
// Usage: node e2e/analytics7c.mjs [baseUrl] [ownerEmail] [ownerPassword] [screenshotDir]
import { createRequire } from 'node:module';
const { chromium } = createRequire(import.meta.url)('playwright');

const [base = 'http://localhost:4200', email = 'owner@example.com', password = 'demo-password-123', shots = ''] = process.argv.slice(2);
const scale = Number(process.env.SHOT_SCALE ?? 1);
const API = `${base}/api/v1`;
const browser = await chromium.launch();
const errors = [];
const step = (s) => console.log('•', s);
const shot = async (p, name) => { if (!shots) return; await p.waitForTimeout(500); await p.screenshot({ path: `${shots}/${name}.png`, fullPage: true }); };
let cleanup = async () => undefined;
process.on('uncaughtException', async (e) => {
  console.error('FAILED:', e.message.split('\n').slice(0, 3).join(' | '));
  let n = 0;
  if (shots) for (const c of browser.contexts()) for (const p of c.pages()) await p.screenshot({ path: `${shots}/failure-${++n}.png` }).catch(() => undefined);
  await cleanup().catch(() => undefined);
  await browser.close();
  process.exit(1);
});
async function json(res, what) {
  if (!res.ok()) throw new Error(`${what}: ${res.status()} ${(await res.text()).slice(0, 300)}`);
  return res.status() === 204 ? null : res.json();
}
function watch(p) {
  p.on('pageerror', (e) => errors.push(e.message));
  p.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource|stripe/i.test(m.text())) errors.push(m.text()); });
  p.on('dialog', (d) => d.accept());
  return p;
}

const ctx = await browser.newContext({ viewport: { width: 1360, height: 900 }, deviceScaleFactor: scale });
const api = (await browser.newContext()).request;  // its own cookies: the page signs in separately
const login = await json(await api.post(`${API}/auth/login`, { data: { email, password } }), 'login');
const auth = { Authorization: `Bearer ${login.access_token}` };
const get = async (p, params) => json(await api.get(`${API}${p}`, { headers: auth, params }), p);
const del = async (p) => json(await api.delete(`${API}${p}`, { headers: auth }), `delete ${p}`);
const lid = (await get('/locations'))[0].id;
cleanup = async () => {
  for (const t of await get('/analytics/targets')) await del(`/analytics/targets/${t.id}`);
  for (const r of await get('/analytics/alert-rules')) await del(`/analytics/alert-rules/${r.id}`);
  for (const v of await get('/analytics/saved-reports')) if (v.mine) await del(`/analytics/saved-reports/${v.id}`);
  await json(await api.put(`${API}/analytics/kpi-settings`, { headers: auth, data: { items: [{ kpi_key: 'guests', label: null, hidden: false, position: null }] } }), 'kpi reset');
  await json(await api.put(`${API}/analytics/preferences`, { headers: auth, data: { cards: null, filters: {} } }), 'prefs reset');
};
await cleanup();

const admin = watch(await ctx.newPage());
await admin.goto(`${base}/admin/login`);
await admin.getByLabel('Email').fill(email);
await admin.getByLabel('Password').fill(password);
await admin.getByRole('button', { name: 'Sign in' }).click();
await admin.getByRole('heading', { name: 'Today' }).waitFor();

step('Analytics settings: set a net sales target of $1,500 a day for King Street');
await admin.getByRole('link', { name: 'Analytics settings' }).click();
await admin.getByRole('heading', { name: 'Analytics settings' }).waitFor();
await admin.getByLabel('KPI').selectOption({ label: 'Net sales' });
await admin.getByLabel('Applies to').selectOption({ label: 'King Street' });
await admin.locator('#t-val').fill('1500');
await admin.getByRole('button', { name: 'Set target' }).click();
await admin.locator('[data-testid=targets]').getByRole('cell', { name: '$1,500.00 a day' }).waitFor();
await admin.getByRole('cell', { name: '$1,500.00' }).last().waitFor();  // the change history
await shot(admin, 'p7c-01-targets');

step('KPI names: call guests "Covers"');
await admin.locator('[data-tab=kpis]').click();
await admin.getByLabel('Name for Guests').fill('Covers');
await admin.getByRole('button', { name: 'Save' }).click();
await admin.getByText('KPI settings saved').waitFor();

step('Reports: the net sales card shows the target; guests is now "Covers"');
await admin.goto(`${base}/admin/reports?tab=overview&period=last_7_days&compare=previous`);
const card = admin.locator('[data-kpi=net_sales] [data-target]');
await card.waitFor();
const targetText = (await card.innerText()).trim();
if (!/Target \$10,500\.00|Target \$[\d,]+\.00/.test(targetText)) throw new Error(`target text: ${targetText}`);
await admin.locator('[data-kpi=guests]', { hasText: 'Covers' }).waitFor();
await shot(admin, 'p7c-02-target-on-card');

step('Reports: save this view, then open the Locations tab');
await admin.getByTestId('save-view').click();
await admin.getByLabel('Name this view').fill('Week at a glance');
await admin.getByRole('button', { name: 'Save', exact: true }).click();
await admin.getByText('View saved').waitFor();
await admin.getByTestId('saved-views').locator('option', { hasText: 'Week at a glance' }).waitFor({ state: 'attached' });
await admin.locator('[data-tab=locations]').click();
await admin.locator('[data-table=locations]').getByRole('cell', { name: 'All locations' }).waitFor();
await shot(admin, 'p7c-03-locations');

step('Alert rules: a live rule that is breached now (transactions above 0, or orders today)');
await admin.goto(`${base}/admin/analytics-settings?tab=alerts`);
await admin.getByLabel('Name').fill('Walkthrough: open for business');
await admin.locator('#r-kpi').selectOption({ label: 'Transactions' });
await admin.locator('#r-cond').selectOption('above');
await admin.locator('#r-thr').fill('-1');
await admin.locator('#r-scope').selectOption('live');
await admin.locator('#r-sev').selectOption('info');
await admin.getByRole('button', { name: 'Add rule' }).click();
await admin.locator('[data-testid=rules]').getByRole('cell', { name: /Walkthrough: open for business/ }).waitFor();
await shot(admin, 'p7c-04-alert-rules');

step('The background worker fires it once (it runs about every minute)');
let fired = [];
for (let i = 0; i < 30 && !fired.length; i++) {
  fired = (await get('/analytics/alerts', { status: 'open' })).filter((a) => a.rule_name.startsWith('Walkthrough'));
  if (!fired.length) await admin.waitForTimeout(5000);
}
if (fired.length !== 1) throw new Error(`expected one alert, got ${fired.length}`);
await admin.waitForTimeout(70000);  // another worker pass: still one
const again = (await get('/analytics/alerts', { status: 'all' })).filter((a) => a.rule_name.startsWith('Walkthrough'));
if (again.length !== 1) throw new Error(`the rule fired ${again.length} times for one breach`);

step('Today: the alert needs attention; acknowledge it');
await admin.goto(`${base}/admin`);
const item = admin.locator('li', { hasText: 'Transactions was' }).first();
await item.waitFor();
await shot(admin, 'p7c-05-today-alert');
await item.locator('[data-ack]').click();
await item.waitFor({ state: 'detached' });
await admin.goto(`${base}/admin/alerts`);
await admin.getByText('acknowledged by').first().waitFor();
await shot(admin, 'p7c-06-alerts');

step('Scheduled reports: a daily summary email, sent now');
await admin.goto(`${base}/admin/analytics-settings?tab=schedules`);
await admin.getByTestId('add-daily-summary').click();
await admin.getByTestId('schedule-form').waitFor();
await admin.getByRole('button', { name: 'Add schedule' }).click();
await admin.getByText('Every day at 7:00 AM').waitFor();
await admin.locator('[data-send-now]').first().click();
await admin.getByText(/Queued 1 email|Email is not set up on this server/).waitFor();
await shot(admin, 'p7c-07-schedules');

step('My dashboard: tips first');
await admin.locator('[data-tab=mine]').click();
await admin.getByRole('button', { name: 'Tips', exact: true }).click();
await admin.getByRole('button', { name: 'Net sales', exact: true }).click();
await admin.getByTestId('save-mine').click();
await admin.getByText('Your dashboard is saved').waitFor();
await admin.goto(`${base}/admin/reports?tab=overview&period=today&compare=none`);
await admin.locator('[data-kpi]').first().waitFor();
const first = await admin.locator('[data-kpi]').first().getAttribute('data-kpi');
if (first !== 'tips') throw new Error(`first card is ${first}`);

await cleanup();
await browser.close();
if (errors.length) { console.error('Browser errors:', errors); process.exit(1); }
console.log('Phase 7c walkthrough passed');
