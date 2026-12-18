import { DatePipe } from '@angular/common';
import { Component, effect, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { DomSanitizer, SafeHtml } from '@angular/platform-browser';
import { HttpClient, HttpContext } from '@angular/common/http';
import { firstValueFrom } from 'rxjs';
import { Api, API_BASE, SCOPE } from '../../core/api';
import { Modal } from '../../shared/modal';
import { MoneyPipe, toCents, toDollars } from '../../shared/money';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

type Tab = 'settings' | 'qr' | 'promos' | 'couriers' | 'customers' | 'messages';
const DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

interface Storefront {
  slug: string; enabled: boolean; display_name: string | null; description: string | null; brand_color: string | null;
  logo_url: string | null; hero_image_url: string | null; pickup_enabled: boolean; delivery_enabled: boolean; accept_mode: 'auto' | 'manual';
  hours: Record<string, string[][]>; prep_minutes: number; slot_minutes: number; days_ahead: number; max_orders_per_slot: number | null;
  paused_until: string | null; pay_online: boolean; pay_in_store: boolean; tips_online: boolean;
  delivery_provider: 'own' | 'uber_direct' | 'doordash_drive'; delivery_fee_cents: number; delivery_min_subtotal_cents: number;
  delivery_minutes: number; delivery_postal_prefixes: string[]; qr_enabled: boolean; qr_order_mode: 'scan' | 'staff'; qr_auto_send: boolean;
  qr_pay_online: boolean; qr_assistance: boolean; qr_session_minutes: number; notify_email: boolean; notify_sms: boolean;
  location_id: string; public_url: string; online_payments_ready: boolean; email_configured: boolean; sms_configured: boolean;
}
interface TableQr { table_id: string; label: string; area: string | null; url: string | null; session_open: boolean; }
interface Promo {
  id?: string; code: string; description: string | null; discount_type: 'percent' | 'amount'; value: string; max_discount_cents: number | null;
  min_subtotal_cents: number; starts_at: string | null; ends_at: string | null; max_redemptions: number | null; max_per_customer: number | null;
  location_ids: string[]; channels: ('pickup' | 'delivery')[]; is_active: boolean; redemption_count?: number;
}
interface Integration { id: string; provider: string; is_active: boolean; sandbox: boolean; credential_hint: string | null; pickup_instructions: string | null; last_error: string | null; verified_at: string | null; webhook_url: string; }
interface CustomerRow { id: string; email: string | null; first_name: string; last_name: string | null; phone: string | null; marketing_opt_in: boolean; created_at: string; visit_count: number; last_visit_at: string | null; }
interface Message { id: string; channel: string; kind: string; to_address: string; status: string; attempts: number; error: string | null; sent_at: string | null; created_at: string; }

const COURIERS = [
  { code: 'uber_direct', name: 'Uber Direct', fields: [['customer_id', 'Customer ID'], ['client_id', 'Client ID'], ['client_secret', 'Client secret'], ['webhook_signing_key', 'Webhook signing key (optional)']] },
  { code: 'doordash_drive', name: 'DoorDash Drive', fields: [['developer_id', 'Developer ID'], ['key_id', 'Key ID'], ['signing_secret', 'Signing secret'], ['webhook_token', 'Webhook token (optional)']] },
] as const;

/** Online ordering set-up for the selected location: the ordering page, QR codes, promo codes, couriers,
 *  customers and the customer message log. */
@Component({
  selector: 'app-online',
  imports: [FormsModule, Modal, DatePipe, MoneyPipe],
  template: `
    <div class="d-flex align-items-center mb-3 flex-wrap gap-2">
      <h1 class="h3 me-auto mb-0">Online ordering · {{ ctx.location()?.name }}</h1>
      @if (sf(); as s) {
        @if (s.enabled) {
          <a class="btn btn-outline-primary" [href]="s.public_url" target="_blank" rel="noopener" data-test="open-portal"><i class="bi bi-box-arrow-up-right me-1"></i>Open ordering page</a>
        }
      }
    </div>
    <ul class="nav nav-tabs mb-3">
      @for (t of tabs; track t.key) {
        <li class="nav-item"><button class="nav-link" [class.active]="tab() === t.key" (click)="go(t.key)" [attr.data-test]="'tab-' + t.key">
          <i class="bi me-1" [class]="t.icon"></i>{{ t.label }}</button></li>
      }
    </ul>

    @if (sf(); as s) {
      @switch (tab()) {
        @case ('settings') {
          @if (!s.online_payments_ready) {
            <div class="alert alert-info small"><i class="bi bi-info-circle me-1"></i>Online card payments are not available yet: the restaurant's Stripe account must be
              connected under <strong>Payments</strong> and the server needs a Stripe publishable key. Customers can still order and pay in store.</div>
          }
          <div class="row g-3">
            <div class="col-lg-6">
              <div class="card mb-3"><div class="card-body">
                <div class="form-check form-switch mb-3"><input class="form-check-input" type="checkbox" id="en" [(ngModel)]="form.enabled" data-test="sf-enabled">
                  <label class="form-check-label fw-semibold" for="en">Take online orders</label></div>
                <label class="form-label small" for="slug">Web address</label>
                <div class="input-group mb-1"><span class="input-group-text small">{{ origin }}/order/</span>
                  <input id="slug" class="form-control" [(ngModel)]="form.slug" data-test="sf-slug"></div>
                <div class="form-text mb-3">Temporary address. A custom domain comes later; old links will redirect.</div>
                <div class="row g-2">
                  <div class="col-sm-7"><label class="form-label small" for="dn">Name shown to customers</label>
                    <input id="dn" class="form-control" [(ngModel)]="form.display_name" [placeholder]="ctx.restaurant()?.name"></div>
                  <div class="col-sm-5"><label class="form-label small" for="bc">Brand colour</label>
                    <input id="bc" type="color" class="form-control form-control-color w-100" [ngModel]="form.brand_color || '#0d6efd'" (ngModelChange)="form.brand_color = $event"></div>
                  <div class="col-12"><label class="form-label small" for="ds">Description</label>
                    <textarea id="ds" class="form-control" rows="2" [(ngModel)]="form.description"></textarea></div>
                  <div class="col-sm-6"><label class="form-label small" for="lg">Logo URL</label><input id="lg" class="form-control" [(ngModel)]="form.logo_url" placeholder="https://"></div>
                  <div class="col-sm-6"><label class="form-label small" for="hi">Banner image URL</label><input id="hi" class="form-control" [(ngModel)]="form.hero_image_url" placeholder="https://"></div>
                </div>
              </div></div>
              <div class="card mb-3"><div class="card-body">
                <h2 class="h6">Orders</h2>
                <div class="d-flex gap-3 mb-2">
                  <div class="form-check"><input class="form-check-input" type="checkbox" id="pk" [(ngModel)]="form.pickup_enabled"><label class="form-check-label" for="pk">Pickup</label></div>
                  <div class="form-check"><input class="form-check-input" type="checkbox" id="dl" [(ngModel)]="form.delivery_enabled" data-test="sf-delivery"><label class="form-check-label" for="dl">Delivery</label></div>
                </div>
                <label class="form-label small" for="am">New orders</label>
                <select id="am" class="form-select mb-2" [(ngModel)]="form.accept_mode" data-test="sf-accept">
                  <option value="auto">Accept automatically and send to the kitchen</option>
                  <option value="manual">Staff accept each order on the POS</option></select>
                <div class="row g-2">
                  <div class="col-6 col-md-3"><label class="form-label small" for="pm">Prep (min)</label><input id="pm" type="number" class="form-control" [(ngModel)]="form.prep_minutes" min="0"></div>
                  <div class="col-6 col-md-3"><label class="form-label small" for="sm">Slot (min)</label><input id="sm" type="number" class="form-control" [(ngModel)]="form.slot_minutes" min="5"></div>
                  <div class="col-6 col-md-3"><label class="form-label small" for="da">Days ahead</label><input id="da" type="number" class="form-control" [(ngModel)]="form.days_ahead" min="0"></div>
                  <div class="col-6 col-md-3"><label class="form-label small" for="mx">Max / slot</label><input id="mx" type="number" class="form-control" [(ngModel)]="form.max_orders_per_slot" min="1" placeholder="No limit"></div>
                </div>
              </div></div>
              <div class="card mb-3"><div class="card-body">
                <h2 class="h6">Payment</h2>
                <div class="form-check"><input class="form-check-input" type="checkbox" id="po" [(ngModel)]="form.pay_online"><label class="form-check-label" for="po">Pay online (card, Apple Pay, Google Pay)</label></div>
                <div class="form-check"><input class="form-check-input" type="checkbox" id="ps" [(ngModel)]="form.pay_in_store"><label class="form-check-label" for="ps">Pay at pickup / to own driver</label></div>
                <div class="form-check"><input class="form-check-input" type="checkbox" id="to" [(ngModel)]="form.tips_online"><label class="form-check-label" for="to">Ask for a tip when paying online</label></div>
              </div></div>
            </div>
            <div class="col-lg-6">
              <div class="card mb-3"><div class="card-body">
                <h2 class="h6">Opening hours <span class="text-secondary small fw-normal">({{ ctx.location()?.timezone }})</span></h2>
                @for (d of days; track $index; let di = $index) {
                  <div class="d-flex align-items-center gap-2 mb-1 small">
                    <span style="width: 90px">{{ d }}</span>
                    @if (hours[di].length) {
                      <div class="d-flex flex-column gap-1">
                        @for (w of hours[di]; track $index; let wi = $index) {
                          <div class="d-flex gap-1 align-items-center">
                            <input type="time" class="form-control form-control-sm" [(ngModel)]="w[0]" [attr.aria-label]="d + ' opens'">–
                            <input type="time" class="form-control form-control-sm" [(ngModel)]="w[1]" [attr.aria-label]="d + ' closes'">
                            <button class="btn btn-sm btn-link text-danger" (click)="removeWindow(di, wi)" aria-label="Remove"><i class="bi bi-x"></i></button>
                          </div>
                        }
                      </div>
                    } @else { <span class="text-secondary">Closed</span> }
                    <button class="btn btn-sm btn-link ms-auto" (click)="addWindow(di)">Add hours</button>
                  </div>
                }
                <div class="form-text">A closing time before the opening time runs past midnight.</div>
              </div></div>
              @if (form.delivery_enabled) {
                <div class="card mb-3"><div class="card-body">
                  <h2 class="h6">Delivery</h2>
                  <label class="form-label small" for="dp">Who delivers</label>
                  <select id="dp" class="form-select mb-2" [(ngModel)]="form.delivery_provider" data-test="sf-provider">
                    <option value="own">Our own drivers</option>
                    @for (c of couriers; track c.code) { <option [value]="c.code" [disabled]="!connected(c.code)">{{ c.name }}{{ connected(c.code) ? '' : ' (connect under Couriers)' }}</option> }
                  </select>
                  <div class="row g-2">
                    <div class="col-4"><label class="form-label small" for="df">Fee ($)</label><input id="df" type="number" step="0.01" class="form-control" [(ngModel)]="feeDollars" min="0"></div>
                    <div class="col-4"><label class="form-label small" for="dm">Minimum ($)</label><input id="dm" type="number" step="0.01" class="form-control" [(ngModel)]="minDollars" min="0"></div>
                    <div class="col-4"><label class="form-label small" for="dt">Travel (min)</label><input id="dt" type="number" class="form-control" [(ngModel)]="form.delivery_minutes" min="5"></div>
                    <div class="col-12"><label class="form-label small" for="pp">Postal areas served</label>
                      <input id="pp" class="form-control" [(ngModel)]="prefixes" placeholder="e.g. M5V, M5H, M4Y (blank = anywhere)"></div>
                  </div>
                </div></div>
              }
              <div class="card mb-3"><div class="card-body">
                <h2 class="h6">QR-code table ordering</h2>
                <div class="form-check form-switch mb-2"><input class="form-check-input" type="checkbox" id="qr" [(ngModel)]="form.qr_enabled" data-test="sf-qr"><label class="form-check-label" for="qr">Guests can order from the table's QR code</label></div>
                @if (form.qr_enabled) {
                  <select class="form-select mb-2" [(ngModel)]="form.qr_order_mode" aria-label="Who starts ordering">
                    <option value="scan">Guests start ordering by scanning</option>
                    <option value="staff">A server opens the table first (on the POS)</option></select>
                  <div class="form-check"><input class="form-check-input" type="checkbox" id="qa" [(ngModel)]="form.qr_auto_send"><label class="form-check-label" for="qa">Send guests' orders straight to the kitchen</label></div>
                  <div class="form-check"><input class="form-check-input" type="checkbox" id="qp" [(ngModel)]="form.qr_pay_online"><label class="form-check-label" for="qp">Guests can pay the bill online</label></div>
                  <div class="form-check mb-2"><input class="form-check-input" type="checkbox" id="qs" [(ngModel)]="form.qr_assistance"><label class="form-check-label" for="qs">"Call server" button</label></div>
                  <label class="form-label small" for="qm">End ordering after this many minutes without activity</label>
                  <input id="qm" type="number" class="form-control" style="max-width: 140px" [(ngModel)]="form.qr_session_minutes" min="15">
                }
              </div></div>
              <div class="card mb-3"><div class="card-body">
                <h2 class="h6">Customer messages</h2>
                <div class="form-check"><input class="form-check-input" type="checkbox" id="ne" [(ngModel)]="form.notify_email"><label class="form-check-label" for="ne">Email order updates
                  @if (!s.email_configured) { <span class="badge text-bg-warning">Email not set up on the server</span> }</label></div>
                <div class="form-check"><input class="form-check-input" type="checkbox" id="ns" [(ngModel)]="form.notify_sms"><label class="form-check-label" for="ns">Text message updates (customers opt in)
                  @if (!s.sms_configured) { <span class="badge text-bg-warning">SMS not set up on the server</span> }</label></div>
              </div></div>
            </div>
          </div>
          <div class="sticky-bottom bg-body py-2 border-top text-end">
            <button class="btn btn-primary btn-lg" (click)="save()" [disabled]="busy()" data-test="sf-save">Save</button>
          </div>
        }

        @case ('qr') {
          <div class="d-flex mb-2 align-items-center"><p class="text-secondary small me-auto mb-0">Print each table's code and place it on the table. Issuing a new code stops the old one working.
            @if (!s.qr_enabled) { <strong class="text-danger">Table ordering is off in Settings.</strong> }</p>
            <button class="btn btn-outline-secondary" (click)="printQr()"><i class="bi bi-printer me-1"></i>Print all</button></div>
          <div class="row g-3 qr-sheet">
            @for (t of qr(); track t.table_id) {
              <div class="col-sm-6 col-md-4 col-xl-3"><div class="card h-100 text-center qr-card"><div class="card-body">
                <div class="fw-bold fs-5">Table {{ t.label }}</div>
                @if (svgs()[t.table_id]; as svg) { <div class="qr-img my-2" [innerHTML]="svg"></div> }
                <div class="small">Scan to order{{ s.qr_pay_online ? ' & pay' : '' }}</div>
                <div class="small text-secondary text-break no-print">{{ t.url }}</div>
                <div class="no-print mt-2">
                  @if (t.session_open) { <span class="badge text-bg-success me-1">Ordering now</span> }
                  <button class="btn btn-sm btn-outline-danger" (click)="rotate(t)">New code</button></div>
              </div></div></div>
            } @empty { <p class="text-secondary">Add tables under Floor &amp; tables first.</p> }
          </div>
        }

        @case ('promos') {
          <div class="d-flex mb-2"><p class="text-secondary small me-auto mb-0">Codes customers enter at checkout. Shared by all locations unless limited.</p>
            <button class="btn btn-primary" (click)="editPromo()" data-test="add-promo"><i class="bi bi-plus-lg me-1"></i>Add code</button></div>
          <div class="card"><div class="table-responsive"><table class="table align-middle mb-0">
            <thead><tr><th>Code</th><th>Discount</th><th>Conditions</th><th>Used</th><th></th></tr></thead>
            <tbody>
              @for (p of promos(); track p.id) {
                <tr [class.text-secondary]="!p.is_active">
                  <td class="fw-semibold font-monospace">{{ p.code }} @if (!p.is_active) { <span class="badge text-bg-secondary">Off</span> }</td>
                  <td>{{ p.discount_type === 'percent' ? (+p.value) + '%' : (toCents(+p.value / 100) | money) }}@if (p.max_discount_cents) { (max {{ p.max_discount_cents | money }}) }</td>
                  <td class="small">@if (p.min_subtotal_cents) { Min {{ p.min_subtotal_cents | money }} · } {{ p.channels.join(' & ') }}
                    @if (p.ends_at) { · until {{ p.ends_at | date: 'mediumDate' }} }</td>
                  <td>{{ p.redemption_count }}@if (p.max_redemptions) { / {{ p.max_redemptions }} }</td>
                  <td class="text-end text-nowrap">
                    <button class="btn btn-sm btn-outline-secondary me-1" (click)="editPromo(p)" aria-label="Edit"><i class="bi bi-pencil"></i></button>
                    <button class="btn btn-sm btn-outline-danger" (click)="deletePromo(p)" aria-label="Delete"><i class="bi bi-trash"></i></button></td>
                </tr>
              } @empty { <tr><td colspan="5" class="text-secondary">No promo codes.</td></tr> }
            </tbody></table></div></div>
        }

        @case ('couriers') {
          <p class="text-secondary small">Connect the restaurant's own business account with a courier service. Couriers are booked
            automatically when the kitchen starts a delivery order, and the courier fee is billed to that account.
            Credentials are encrypted and never shown again. SkipTheDishes has no public delivery API, so it is not offered.</p>
          <div class="row g-3">
            @for (c of couriers; track c.code) {
              @let i = integration(c.code);
              <div class="col-lg-6"><div class="card h-100"><div class="card-body">
                <div class="d-flex align-items-center mb-2"><h2 class="h5 me-auto mb-0">{{ c.name }}</h2>
                  @if (i) { <span class="badge" [class]="i.last_error ? 'text-bg-danger' : i.verified_at ? 'text-bg-success' : 'text-bg-secondary'">
                    {{ i.last_error ? 'Error' : i.verified_at ? 'Verified' : 'Not tested' }}</span>
                    @if (i.sandbox) { <span class="badge text-bg-warning ms-1">Test mode</span> } }</div>
                @if (i) { <p class="small mb-1">Connected · {{ i.credential_hint }}</p>
                  @if (i.last_error) { <p class="small text-danger">{{ i.last_error }}</p> }
                  <p class="small text-secondary text-break">Webhook URL: <code>{{ i.webhook_url }}</code></p> }
                @for (f of c.fields; track f[0]) {
                  <input class="form-control form-control-sm mb-1" [type]="f[0].includes('secret') || f[0].includes('token') || f[0].includes('key') ? 'password' : 'text'"
                    [placeholder]="f[1] + (i ? ' (leave blank to keep)' : '')" [(ngModel)]="creds[c.code][f[0]]" autocomplete="off">
                }
                <div class="form-check form-check-inline mt-1"><input class="form-check-input" type="checkbox" [id]="'sb-' + c.code" [(ngModel)]="sandbox[c.code]">
                  <label class="form-check-label small" [for]="'sb-' + c.code">Test (sandbox) account</label></div>
                <input class="form-control form-control-sm mb-2" placeholder="Pickup instructions for couriers" [(ngModel)]="instructions[c.code]">
                <button class="btn btn-sm btn-primary me-1" (click)="saveCourier(c.code)" [disabled]="busy()">Save</button>
                @if (i) {
                  <button class="btn btn-sm btn-outline-secondary me-1" (click)="testCourier(c.code)" [disabled]="busy()">Test connection</button>
                  <button class="btn btn-sm btn-outline-danger" (click)="removeCourier(c.code)" [disabled]="busy()">Disconnect</button>
                }
              </div></div></div>
            }
          </div>
        }

        @case ('customers') {
          <div class="d-flex align-items-center gap-2 mb-2"><input class="form-control" style="max-width: 320px" placeholder="Search name, email, phone" [(ngModel)]="q" (ngModelChange)="loadCustomers()">
            <span class="small text-secondary">Customers with an online account. The full customer list, notes and loyalty are in <a href="/admin/customers">Customers</a>.</span></div>
          <div class="card"><div class="table-responsive"><table class="table align-middle mb-0">
            <thead><tr><th>Name</th><th>Email</th><th>Phone</th><th>Orders</th><th>Last order</th><th>Offers</th></tr></thead>
            <tbody>
              @for (c of customers(); track c.id) {
                <tr><td>{{ c.first_name }} {{ c.last_name }}</td><td>{{ c.email }}</td><td>{{ c.phone }}</td><td>{{ c.visit_count }}</td>
                  <td>{{ c.last_visit_at | date: 'mediumDate' }}</td><td>@if (c.marketing_opt_in) { <i class="bi bi-check-lg text-success"></i> }</td></tr>
              } @empty { <tr><td colspan="6" class="text-secondary">No customer accounts yet.</td></tr> }
            </tbody></table></div></div>
        }

        @case ('messages') {
          <p class="text-secondary small">Emails and text messages sent to customers about their orders. "Skipped" means the channel is not set up on the server.</p>
          <div class="card"><div class="table-responsive"><table class="table table-sm align-middle mb-0">
            <thead><tr><th>When</th><th>Type</th><th>To</th><th>Status</th><th>Detail</th></tr></thead>
            <tbody>
              @for (m of messages(); track m.id) {
                <tr><td class="small">{{ m.created_at | date: 'short' }}</td><td><i class="bi me-1" [class]="m.channel === 'sms' ? 'bi-phone' : 'bi-envelope'"></i>{{ m.kind }}</td>
                  <td class="small">{{ m.to_address }}</td>
                  <td><span class="badge" [class]="statusCls(m.status)">{{ m.status }}</span></td><td class="small text-secondary">{{ m.error }}</td></tr>
              } @empty { <tr><td colspan="5" class="text-secondary">No messages yet.</td></tr> }
            </tbody></table></div></div>
        }
      }
    } @else { <div class="text-center py-5"><span class="spinner-border"></span></div> }

    @if (promo(); as p) {
      <app-modal [title]="p.id ? 'Edit ' + p.code : 'New promo code'" (closed)="promo.set(null)">
        <div class="row g-2">
          <div class="col-6"><label class="form-label small" for="pc">Code</label><input id="pc" class="form-control text-uppercase" [(ngModel)]="p.code" data-test="promo-code"></div>
          <div class="col-6"><label class="form-label small" for="pt">Type</label><select id="pt" class="form-select" [(ngModel)]="p.discount_type">
            <option value="percent">Percent off</option><option value="amount">Dollars off</option></select></div>
          <div class="col-6"><label class="form-label small" for="pv">{{ p.discount_type === 'percent' ? 'Percent' : 'Dollars' }}</label>
            <input id="pv" type="number" class="form-control" [(ngModel)]="promoValue" min="0" step="0.01" data-test="promo-value"></div>
          @if (p.discount_type === 'percent') {
            <div class="col-6"><label class="form-label small" for="pmx">Max discount ($)</label><input id="pmx" type="number" class="form-control" [(ngModel)]="promoMax" min="0" placeholder="No cap"></div>
          }
          <div class="col-6"><label class="form-label small" for="pmin">Minimum order ($)</label><input id="pmin" type="number" class="form-control" [(ngModel)]="promoMin" min="0"></div>
          <div class="col-6"><label class="form-label small" for="pr">Total uses</label><input id="pr" type="number" class="form-control" [(ngModel)]="p.max_redemptions" min="1" placeholder="Unlimited"></div>
          <div class="col-6"><label class="form-label small" for="ppc">Uses per customer</label><input id="ppc" type="number" class="form-control" [(ngModel)]="p.max_per_customer" min="1" placeholder="Unlimited"></div>
          <div class="col-6"><label class="form-label small" for="ps1">Starts</label><input id="ps1" type="datetime-local" class="form-control" [(ngModel)]="promoStart"></div>
          <div class="col-6"><label class="form-label small" for="pe1">Ends</label><input id="pe1" type="datetime-local" class="form-control" [(ngModel)]="promoEnd"></div>
          <div class="col-12 d-flex gap-3">
            <div class="form-check"><input class="form-check-input" type="checkbox" id="cpk" [checked]="p.channels.includes('pickup')" (change)="toggleChannel(p, 'pickup')"><label class="form-check-label" for="cpk">Pickup</label></div>
            <div class="form-check"><input class="form-check-input" type="checkbox" id="cdl" [checked]="p.channels.includes('delivery')" (change)="toggleChannel(p, 'delivery')"><label class="form-check-label" for="cdl">Delivery</label></div>
            <div class="form-check ms-auto"><input class="form-check-input" type="checkbox" id="pa" [(ngModel)]="p.is_active"><label class="form-check-label" for="pa">Active</label></div>
          </div>
          <div class="col-12"><input class="form-control" placeholder="Note (staff only)" [(ngModel)]="p.description"></div>
        </div>
        <div footer><button class="btn btn-secondary" (click)="promo.set(null)">Cancel</button>
          <button class="btn btn-primary ms-2" (click)="savePromo()" [disabled]="busy()" data-test="promo-save">Save</button></div>
      </app-modal>
    }`,
  styles: `.qr-img ::ng-deep svg { width: 180px; height: 180px; }
    @media print { .no-print, :host-context(body) nav, :host-context(body) .nav-tabs, h1, p { display: none !important; } .qr-card { break-inside: avoid; border: 1px solid #000; } }`,
})
export class OnlinePage {
  ctx = inject(AdminContext);
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  private sanitizer = inject(DomSanitizer);
  private http = inject(HttpClient);
  tabs: { key: Tab; label: string; icon: string }[] = [
    { key: 'settings', label: 'Settings', icon: 'bi-sliders' }, { key: 'qr', label: 'Table QR codes', icon: 'bi-qr-code' },
    { key: 'promos', label: 'Promo codes', icon: 'bi-ticket-perforated' }, { key: 'couriers', label: 'Couriers', icon: 'bi-truck' },
    { key: 'customers', label: 'Customers', icon: 'bi-people' }, { key: 'messages', label: 'Messages', icon: 'bi-envelope' },
  ];
  couriers = COURIERS;
  days = DAYS;
  origin = location.origin;
  tab = signal<Tab>('settings');
  sf = signal<Storefront | null>(null);
  qr = signal<TableQr[]>([]);
  svgs = signal<Record<string, SafeHtml>>({});
  promos = signal<Promo[]>([]);
  integrations = signal<Integration[]>([]);
  customers = signal<CustomerRow[]>([]);
  messages = signal<Message[]>([]);
  promo = signal<Promo | null>(null);
  busy = signal(false);
  form: Storefront = {} as Storefront;
  hours: string[][][] = [];
  feeDollars: number | null = 0; minDollars: number | null = 0; prefixes = '';
  promoValue: number | null = null; promoMax: number | null = null; promoMin: number | null = null; promoStart = ''; promoEnd = '';
  creds: Record<string, Record<string, string>> = { uber_direct: {}, doordash_drive: {} };
  sandbox: Record<string, boolean> = { uber_direct: true, doordash_drive: true };
  instructions: Record<string, string> = { uber_direct: '', doordash_drive: '' };
  q = '';
  toCents = toCents;

  constructor() {
    effect(() => { const loc = this.ctx.location(); if (loc) this.load(loc.id); });
  }

  private lid() { return this.ctx.location()!.id; }

  async load(lid: string) {
    this.sf.set(null);
    try {
      const [sf, integ] = await Promise.all([
        this.api.get<Storefront>(`/locations/${lid}/storefront`), this.api.get<Integration[]>(`/locations/${lid}/delivery-integrations`)]);
      this.integrations.set(integ);
      for (const i of integ) { this.sandbox[i.provider] = i.sandbox; this.instructions[i.provider] = i.pickup_instructions ?? ''; }
      this.setForm(sf);
      this.go(this.tab());
    } catch (e) { this.toasts.error(e); }
  }

  private setForm(sf: Storefront) {
    this.sf.set(sf);
    this.form = structuredClone(sf);
    this.hours = DAYS.map((_, i) => (sf.hours[String(i)] ?? []).map((w) => [...w]));
    this.feeDollars = toDollars(sf.delivery_fee_cents); this.minDollars = toDollars(sf.delivery_min_subtotal_cents);
    this.prefixes = sf.delivery_postal_prefixes.join(', ');
  }

  go(t: Tab) {
    this.tab.set(t);
    if (t === 'qr') this.loadQr();
    if (t === 'promos') this.api.get<Promo[]>('/promo-codes').then((p) => this.promos.set(p)).catch((e) => this.toasts.error(e));
    if (t === 'customers') this.loadCustomers();
    if (t === 'messages') this.api.get<Message[]>(`/locations/${this.lid()}/notifications`).then((m) => this.messages.set(m)).catch((e) => this.toasts.error(e));
  }

  addWindow(i: number) { this.hours[i].push(['11:00', '21:00']); }
  removeWindow(i: number, w: number) { this.hours[i].splice(w, 1); }
  connected(code: string) { return this.integrations().some((i) => i.provider === code && i.is_active); }
  integration(code: string) { return this.integrations().find((i) => i.provider === code) ?? null; }
  statusCls(s: string) { return { sent: 'text-bg-success', queued: 'text-bg-info', failed: 'text-bg-danger', skipped: 'text-bg-secondary' }[s] ?? 'text-bg-light'; }

  async save() {
    this.busy.set(true);
    const f = this.form;
    const body: Record<string, unknown> = {};
    for (const k of Object.keys(f) as (keyof Storefront)[]) {
      if (!['location_id', 'public_url', 'online_payments_ready', 'email_configured', 'sms_configured', 'updated_at'].includes(k)) body[k] = f[k];
    }
    body['hours'] = Object.fromEntries(this.hours.map((w, i) => [String(i), w.filter((x) => x[0] && x[1])]));
    body['delivery_fee_cents'] = toCents(this.feeDollars);
    body['delivery_min_subtotal_cents'] = toCents(this.minDollars);
    body['delivery_postal_prefixes'] = this.prefixes.split(/[\s,]+/).filter(Boolean);
    for (const k of ['display_name', 'description', 'logo_url', 'hero_image_url'] as const) body[k] = (f[k] ?? '').toString().trim() || null;
    if (!f.max_orders_per_slot) body['max_orders_per_slot'] = null;
    try {
      this.setForm(await this.api.put<Storefront>(`/locations/${this.lid()}/storefront`, body));
      this.toasts.success('Saved');
    } catch (e) { this.toasts.error(e); }
    finally { this.busy.set(false); }
  }

  async loadQr() {
    try {
      const rows = await this.api.get<TableQr[]>(`/locations/${this.lid()}/table-qr`);
      this.qr.set(rows);
      const svgs: Record<string, SafeHtml> = {};
      await Promise.all(rows.map(async (r) => {
        const svg = await firstValueFrom(this.http.get(`${API_BASE}/tables/${r.table_id}/qr.svg`,
          { responseType: 'text', context: new HttpContext().set(SCOPE, 'admin') }));
        svgs[r.table_id] = this.sanitizer.bypassSecurityTrustHtml(svg);  // generated by our own server (segno)
      }));
      this.svgs.set(svgs);
    } catch (e) { this.toasts.error(e); }
  }

  async rotate(t: TableQr) {
    if (!confirm(`Issue a new code for table ${t.label}? The printed code stops working.`)) return;
    try { await this.api.post(`/tables/${t.table_id}/qr/rotate`); this.loadQr(); this.toasts.success('New code issued; print it.'); }
    catch (e) { this.toasts.error(e); }
  }

  printQr() { window.print(); }

  editPromo(p?: Promo) {
    const x: Promo = p ? structuredClone(p) : { code: '', description: null, discount_type: 'percent', value: '10', max_discount_cents: null, min_subtotal_cents: 0,
      starts_at: null, ends_at: null, max_redemptions: null, max_per_customer: null, location_ids: [], channels: ['pickup', 'delivery'], is_active: true };
    this.promoValue = x.discount_type === 'percent' ? +x.value : +x.value / 100;
    this.promoMax = toDollars(x.max_discount_cents); this.promoMin = toDollars(x.min_subtotal_cents) || null;
    this.promoStart = x.starts_at ? this.local(x.starts_at) : ''; this.promoEnd = x.ends_at ? this.local(x.ends_at) : '';
    this.promo.set(x);
  }

  private local(iso: string) { const d = new Date(iso); return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16); }
  toggleChannel(p: Promo, c: 'pickup' | 'delivery') { p.channels = p.channels.includes(c) ? p.channels.filter((x) => x !== c) : [...p.channels, c]; }

  async savePromo() {
    const p = this.promo()!;
    const body = {
      code: p.code.trim(), description: p.description || null, discount_type: p.discount_type,
      value: p.discount_type === 'percent' ? String(this.promoValue ?? 0) : String(toCents(this.promoValue)),
      max_discount_cents: p.discount_type === 'percent' && this.promoMax ? toCents(this.promoMax) : null, min_subtotal_cents: toCents(this.promoMin),
      starts_at: this.promoStart ? new Date(this.promoStart).toISOString() : null, ends_at: this.promoEnd ? new Date(this.promoEnd).toISOString() : null,
      max_redemptions: p.max_redemptions || null, max_per_customer: p.max_per_customer || null, location_ids: p.location_ids, channels: p.channels, is_active: p.is_active,
    };
    this.busy.set(true);
    try {
      if (p.id) await this.api.put(`/promo-codes/${p.id}`, body); else await this.api.post('/promo-codes', body);
      this.promo.set(null);
      this.go('promos');
      this.toasts.success('Saved');
    } catch (e) { this.toasts.error(e); }
    finally { this.busy.set(false); }
  }

  async deletePromo(p: Promo) {
    if (!confirm(`Delete ${p.code}?`)) return;
    try { await this.api.delete(`/promo-codes/${p.id}`); this.go('promos'); } catch (e) { this.toasts.error(e); }
  }

  async saveCourier(code: string) {
    const entered = Object.fromEntries(Object.entries(this.creds[code]).filter(([, v]) => v?.trim()));
    const existing = this.integration(code);
    this.busy.set(true);
    try {
      await this.api.put(`/locations/${this.lid()}/delivery-integrations/${code}`, {
        credentials: Object.keys(entered).length || !existing ? entered : null, sandbox: this.sandbox[code], is_active: true,
        pickup_instructions: this.instructions[code] || null });
      this.creds[code] = {};
      this.integrations.set(await this.api.get<Integration[]>(`/locations/${this.lid()}/delivery-integrations`));
      this.toasts.success('Saved');
    } catch (e) { this.toasts.error(e); }
    finally { this.busy.set(false); }
  }

  async testCourier(code: string) {
    this.busy.set(true);
    try {
      const r = await this.api.post<Integration>(`/locations/${this.lid()}/delivery-integrations/${code}/test`);
      this.integrations.update((xs) => xs.map((x) => x.provider === code ? r : x));
      if (r.last_error) this.toasts.show(r.last_error, 'danger', 6000); else this.toasts.success('Connected');
    } catch (e) { this.toasts.error(e); }
    finally { this.busy.set(false); }
  }

  async removeCourier(code: string) {
    if (!confirm('Disconnect this courier account?')) return;
    try {
      await this.api.delete(`/locations/${this.lid()}/delivery-integrations/${code}`);
      this.integrations.update((xs) => xs.filter((x) => x.provider !== code));
    } catch (e) { this.toasts.error(e); }
  }

  async loadCustomers() {
    try { this.customers.set((await this.api.get<{ items: CustomerRow[] }>('/customers', { q: this.q.trim() || null, segment: 'account' })).items); }
    catch (e) { this.toasts.error(e); }
  }
}
