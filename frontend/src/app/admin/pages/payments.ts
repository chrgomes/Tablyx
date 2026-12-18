import { DatePipe } from '@angular/common';
import { Component, OnInit, computed, effect, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute } from '@angular/router';
import { Api } from '../../core/api';
import { AdminSession } from '../../core/admin-session';
import { PaymentSettings, PaymentsStatus, Reader } from '../../core/models';
import { Modal } from '../../shared/modal';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

/** Payment account (Stripe Connect), location payment settings and card readers. */
@Component({
  selector: 'app-payments',
  imports: [FormsModule, Modal, DatePipe],
  template: `
    <div class="d-flex align-items-center mb-3">
      <h1 class="h3 me-auto mb-0">Payments</h1>
      @if (status()?.test_mode) { <span class="badge text-bg-warning fs-6"><i class="bi bi-cone-striped me-1"></i>Stripe test mode</span> }
    </div>

    <!-- merchant account -->
    <div class="card mb-4">
      <div class="card-header fw-semibold">Card payments account · {{ ctx.restaurant()?.name }}</div>
      <div class="card-body">
        @if (!status()) { <span class="spinner-border spinner-border-sm"></span> }
        @else if (!status()!.card_provider_configured) {
          <div class="alert alert-secondary mb-0" data-test="not-configured"><i class="bi bi-info-circle me-1"></i>
            Card payments are not configured on this server yet. Cash payments work now. Card payments start once the platform's
            Stripe key is set up.</div>
        } @else if (!status()!.merchant_account) {
          <p>Each restaurant takes card payments through <strong>its own Stripe account</strong>: card sales are paid straight to
            the restaurant's bank account, and the restaurant pays Stripe's processing fees. Identity and bank details are entered
            on Stripe's secure pages, never in this app.</p>
          @if (session.has('tenant.manage')) {
            <button class="btn btn-primary" [disabled]="busy()" (click)="createAccount()"><i class="bi bi-stripe me-1"></i>Set up card payments</button>
          } @else { <p class="text-secondary mb-0">Ask the owner to set up card payments.</p> }
        } @else {
          @let m = status()!.merchant_account!;
          <div class="d-flex flex-wrap align-items-center gap-3">
            <div>
              <span class="badge fs-6" [class]="statusClass(m.status)">{{ statusText(m.status) }}</span>
              <span class="ms-2 small text-secondary">Stripe account {{ m.provider_account_id }}</span>
            </div>
            <div class="small"><i class="bi me-1" [class]="m.charges_enabled ? 'bi-check-circle text-success' : 'bi-x-circle text-secondary'"></i>Card payments
              <i class="bi ms-3 me-1" [class]="m.payouts_enabled ? 'bi-check-circle text-success' : 'bi-x-circle text-secondary'"></i>Payouts</div>
            <div class="ms-auto d-flex gap-2">
              @if (session.has('tenant.manage')) {
                @if (m.status !== 'active' || m.requirements_due.length) {
                  <button class="btn btn-primary" [disabled]="busy()" (click)="onboard()"><i class="bi bi-box-arrow-up-right me-1"></i>
                    {{ m.details_submitted ? 'Update details on Stripe' : 'Continue setup on Stripe' }}</button>
                }
                <button class="btn btn-outline-secondary" [disabled]="busy()" (click)="syncAccount()"><i class="bi bi-arrow-repeat me-1"></i>Refresh</button>
              }
            </div>
          </div>
          @if (m.requirements_due.length) {
            <div class="alert alert-warning small mt-3 mb-0">Stripe needs more information: {{ m.requirements_due.length }} item(s) outstanding.</div>
          }
          @if (m.platform_fee_bps || m.platform_fee_fixed_cents) {
            <p class="small text-secondary mt-3 mb-0">Platform fee per card payment: {{ m.platform_fee_bps / 100 }}% + {{ m.platform_fee_fixed_cents }}¢.</p>
          }
        }
      </div>
    </div>

    <!-- location settings -->
    <div class="d-flex align-items-center mb-2">
      <h2 class="h5 me-auto mb-0">At {{ ctx.location()?.name }}</h2>
      @if (ctx.locations().length > 1) {
        <select class="form-select form-select-sm w-auto" [ngModel]="ctx.location()?.id" (ngModelChange)="ctx.selectLocation($event)" aria-label="Location">
          @for (l of ctx.locations(); track l.id) { <option [value]="l.id">{{ l.name }}</option> }</select>
      }
    </div>
    <div class="row g-4">
      <div class="col-lg-5">
        <div class="card h-100">
          <div class="card-header fw-semibold">Payment options</div>
          @if (settings(); as s) {
            <form class="card-body" (ngSubmit)="saveSettings(s)">
              <div class="form-check form-switch mb-2"><input class="form-check-input" type="checkbox" id="ce" name="ce" [(ngModel)]="s.cash_enabled"><label class="form-check-label" for="ce">Accept cash</label></div>
              <div class="form-check form-switch mb-2"><input class="form-check-input" type="checkbox" id="ke" name="ke" [(ngModel)]="s.card_enabled"><label class="form-check-label" for="ke">Accept cards</label></div>
              <div class="form-check form-switch mb-2"><input class="form-check-input" type="checkbox" id="te" name="te" [(ngModel)]="s.tips_enabled"><label class="form-check-label" for="te">Ask for tips</label></div>
              @if (s.tips_enabled) {
                <label class="form-label small" for="tp">Tip suggestions (%)</label>
                <input id="tp" class="form-control mb-2" name="tp" [(ngModel)]="tipText" placeholder="15, 18, 20">
                <div class="form-check mb-3"><input class="form-check-input" type="checkbox" id="tc" name="tc" [(ngModel)]="s.tip_custom_allowed"><label class="form-check-label" for="tc">Allow a custom tip</label></div>
              }
              <label class="form-label small" for="rh">Receipt header</label>
              <input id="rh" class="form-control mb-2" name="rh" [(ngModel)]="s.receipt_header" maxlength="300">
              <label class="form-label small" for="rf">Receipt footer</label>
              <input id="rf" class="form-control mb-3" name="rf" [(ngModel)]="s.receipt_footer" maxlength="300" placeholder="e.g. Thanks for visiting!">
              @if (session.has('payments.manage')) { <button class="btn btn-primary" [disabled]="busy()">Save</button> }
            </form>
          }
        </div>
      </div>
      <div class="col-lg-7">
        <div class="card h-100">
          <div class="card-header d-flex align-items-center"><span class="fw-semibold me-auto">Card readers</span>
            @if (session.has('payments.manage') && canAddReader()) {
              <button class="btn btn-sm btn-primary" (click)="startAdd()"><i class="bi bi-plus-lg me-1"></i>Add reader</button>
            }
          </div>
          <div class="table-responsive">
            <table class="table align-middle mb-0">
              <tbody>
                @for (r of readers(); track r.id) {
                  <tr>
                    <td><div class="fw-semibold">{{ r.label }} @if (r.is_simulated) { <span class="badge text-bg-warning">Simulated</span> }</div>
                      <div class="small text-secondary">{{ r.device_type ?? 'Reader' }} · {{ r.serial_number }}</div></td>
                    <td><span class="badge" [class]="r.status === 'online' ? 'text-bg-success' : 'text-bg-secondary'">{{ r.status }}</span>
                      @if (r.last_seen_at) { <div class="small text-secondary">{{ r.last_seen_at | date: 'short' }}</div> }</td>
                    <td class="text-end text-nowrap">
                      <button class="btn btn-sm btn-outline-secondary me-1" (click)="syncReader(r)" aria-label="Refresh status"><i class="bi bi-arrow-repeat"></i></button>
                      @if (session.has('payments.manage')) { <button class="btn btn-sm btn-outline-danger" (click)="removeReader(r)">Remove</button> }
                    </td>
                  </tr>
                } @empty {
                  <tr><td class="text-secondary py-4 text-center">
                    @if (canAddReader()) { No card readers yet. Add a Stripe smart reader (WisePOS E or S700) with the pairing code on its screen. }
                    @else { Card readers can be added once card payments are set up. }</td></tr>
                }
              </tbody>
            </table>
          </div>
          <div class="card-footer small text-secondary">Set which reader each terminal uses on the <strong>Devices</strong> page. Tap to Pay on
            iPhone/Android comes with the native POS app; web browsers cannot accept cards over NFC.</div>
        </div>
      </div>
    </div>

    @if (adding) {
      <app-modal title="Add a card reader" (closed)="adding = null">
        <form id="ar" class="row g-3" (ngSubmit)="addReader()">
          <div class="col-12"><label class="form-label" for="rl">Name</label><input id="rl" class="form-control" name="rl" [(ngModel)]="adding.label" required placeholder="e.g. Front counter"></div>
          <div class="col-12"><label class="form-label" for="rc">Pairing code</label><input id="rc" class="form-control" name="rc" [(ngModel)]="adding.code" required autocomplete="off">
            <div class="form-text">On the reader: Settings → Generate pairing code.
              @if (status()?.test_mode) { In test mode, enter <code>simulated-wpe</code> to add Stripe's simulated reader. }</div></div>
        </form>
        <div footer><button class="btn btn-secondary" (click)="adding = null">Cancel</button><button class="btn btn-primary" form="ar" [disabled]="busy()">Add reader</button></div>
      </app-modal>
    }`,
})
export class PaymentsPage implements OnInit {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  private route = inject(ActivatedRoute);
  session = inject(AdminSession);
  ctx = inject(AdminContext);
  status = signal<PaymentsStatus | null>(null);
  settings = signal<PaymentSettings | null>(null);
  readers = signal<Reader[]>([]);
  busy = signal(false);
  tipText = '';
  adding: { label: string; code: string } | null = null;
  canAddReader = computed(() => !!this.status()?.card_provider_configured && !!this.status()?.merchant_account?.charges_enabled);

  constructor() {
    effect(() => { const loc = this.ctx.location(); if (loc) this.loadLocation(loc.id); });
  }

  async ngOnInit() {
    await this.loadStatus();
    if (this.route.snapshot.queryParamMap.get('onboarding') === 'return' && this.status()?.merchant_account) await this.syncAccount();
  }

  async loadStatus() {
    const r = this.ctx.restaurant(); if (!r) return;
    try { this.status.set(await this.api.get<PaymentsStatus>(`/restaurants/${r.id}/payments-status`)); } catch (e) { this.toasts.error(e); }
  }
  async loadLocation(id: string) {
    try {
      const [s, rd] = await Promise.all([this.api.get<PaymentSettings>(`/locations/${id}/payment-settings`),
        this.api.get<Reader[]>('/readers', { location_id: id })]);
      this.tipText = s.tip_percentages.join(', ');
      this.settings.set(s); this.readers.set(rd);
    } catch (e) { this.toasts.error(e); }
  }

  private async act(fn: () => Promise<void>) {
    this.busy.set(true);
    try { await fn(); } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }
  createAccount() {
    return this.act(async () => {
      await this.api.post(`/restaurants/${this.ctx.restaurant()!.id}/merchant-account`);
      await this.loadStatus();
      await this.onboard();
    });
  }
  onboard() {
    return this.act(async () => {
      const { url } = await this.api.post<{ url: string }>(`/restaurants/${this.ctx.restaurant()!.id}/merchant-account/onboarding-link`);
      window.location.assign(url);
    });
  }
  syncAccount() {
    return this.act(async () => {
      await this.api.post(`/restaurants/${this.ctx.restaurant()!.id}/merchant-account/sync`);
      await this.loadStatus();
    });
  }
  saveSettings(s: PaymentSettings) {
    const tips = this.tipText.split(/[,\s]+/).filter(Boolean).map(Number).filter((n) => n > 0);
    return this.act(async () => {
      this.settings.set(await this.api.patch<PaymentSettings>(`/locations/${s.location_id}/payment-settings`, {
        cash_enabled: s.cash_enabled, card_enabled: s.card_enabled, tips_enabled: s.tips_enabled, tip_percentages: tips,
        tip_custom_allowed: s.tip_custom_allowed, receipt_header: s.receipt_header || null, receipt_footer: s.receipt_footer || null }));
      this.toasts.success('Payment options saved');
    });
  }
  startAdd() { this.adding = { label: '', code: this.status()?.test_mode ? 'simulated-wpe' : '' }; }
  addReader() {
    const a = this.adding; const loc = this.ctx.location(); if (!a || !loc) return;
    return this.act(async () => {
      await this.api.post<Reader>('/readers', { location_id: loc.id, registration_code: a.code, label: a.label });
      this.adding = null;
      this.toasts.success('Reader added');
      await this.loadLocation(loc.id);
    });
  }
  syncReader(r: Reader) {
    return this.act(async () => {
      const u = await this.api.post<Reader>(`/readers/${r.id}/sync`);
      this.readers.update((xs) => xs.map((x) => (x.id === u.id ? u : x)));
    });
  }
  removeReader(r: Reader) {
    if (!confirm(`Remove reader "${r.label}"? It will need a new pairing code to be added again.`)) return;
    return this.act(async () => { await this.api.delete(`/readers/${r.id}`); this.readers.update((xs) => xs.filter((x) => x.id !== r.id)); });
  }
  statusText(s: string) { return { onboarding: 'Setup not finished', restricted: 'Needs attention', active: 'Ready for cards', disabled: 'Disabled' }[s] ?? s; }
  statusClass(s: string) { return { onboarding: 'text-bg-secondary', restricted: 'text-bg-warning', active: 'text-bg-success', disabled: 'text-bg-danger' }[s] ?? ''; }
}
