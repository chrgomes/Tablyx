import { DatePipe } from '@angular/common';
import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { toApiError } from '../core/api';
import { MoneyPipe } from '../shared/money';
import { Toasts } from '../shared/toast';
import { CustomerProfile, HistoryOrder, PortalApi, PortalStore, STAGE_LABEL } from './portal-api';

interface TokenOut { access_token: string; expires_at: string; customer: CustomerProfile; }

/** Customer account at this restaurant: sign in / create account, details, past orders and reorder. */
@Component({
  selector: 'app-portal-account',
  imports: [FormsModule, RouterLink, DatePipe, MoneyPipe],
  template: `
    @let s = p.store()!;
    <div class="container py-3" style="max-width: 720px">
      <a [routerLink]="['/order', s.slug]" class="small"><i class="bi bi-chevron-left"></i>Back to menu</a>
      @if (!p.customer()) {
        <div class="card shadow-sm mt-3"><div class="card-body p-4">
          <ul class="nav nav-pills mb-3">
            <li class="nav-item"><button class="nav-link" [class.active]="mode() === 'in'" (click)="mode.set('in')">Sign in</button></li>
            <li class="nav-item"><button class="nav-link" [class.active]="mode() === 'up'" (click)="mode.set('up')" data-test="acct-signup-tab">Create account</button></li>
          </ul>
          @if (error()) { <div class="alert alert-danger py-2 small">{{ error() }}</div> }
          <form (ngSubmit)="submit()">
            @if (mode() === 'up') {
              <div class="row g-2 mb-2">
                <div class="col"><input class="form-control" placeholder="First name" [(ngModel)]="first" name="first" autocomplete="given-name" required data-test="acct-first"></div>
                <div class="col"><input class="form-control" placeholder="Last name" [(ngModel)]="last" name="last" autocomplete="family-name"></div>
              </div>
            }
            <input class="form-control mb-2" type="email" placeholder="Email" [(ngModel)]="email" name="email" autocomplete="email" required data-test="acct-email">
            <input class="form-control mb-2" type="password" [placeholder]="mode() === 'up' ? 'Password (10+ characters)' : 'Password'" [(ngModel)]="password" name="password"
              [autocomplete]="mode() === 'up' ? 'new-password' : 'current-password'" required data-test="acct-password">
            @if (mode() === 'up') {
              <input class="form-control mb-2" type="tel" placeholder="Phone (optional)" [(ngModel)]="phone" name="phone" autocomplete="tel">
              <div class="form-check mb-2"><input class="form-check-input" type="checkbox" id="mk" [(ngModel)]="marketing" name="mk">
                <label class="form-check-label small" for="mk">Email me offers from {{ s.restaurant_name }}</label></div>
            }
            <button class="btn btn-brand w-100" [disabled]="busy()" data-test="acct-submit">{{ mode() === 'up' ? 'Create account' : 'Sign in' }}</button>
          </form>
          <p class="small text-secondary mt-3 mb-0">Your account works at every {{ s.restaurant_name }} location. You can always order as a guest.</p>
        </div></div>
      } @else {
        @let c = p.customer()!;
        <div class="d-flex align-items-center mt-3 mb-2">
          <h1 class="h4 me-auto mb-0">Hi, {{ c.first_name }}</h1>
          <button class="btn btn-sm btn-outline-secondary" (click)="signOut()">Sign out</button>
        </div>
        <div class="card mb-3"><div class="card-body">
          <h2 class="h6">Your details</h2>
          <div class="row g-2">
            <div class="col-sm-6"><input class="form-control" [(ngModel)]="first" name="f" aria-label="First name"></div>
            <div class="col-sm-6"><input class="form-control" [(ngModel)]="last" name="l" aria-label="Last name"></div>
            <div class="col-sm-6"><input class="form-control" type="tel" [(ngModel)]="phone" name="ph" placeholder="Phone" aria-label="Phone"></div>
            <div class="col-sm-6 d-flex align-items-center"><div class="form-check"><input class="form-check-input" type="checkbox" id="mk2" [(ngModel)]="marketing" name="mk2">
              <label class="form-check-label small" for="mk2">Email me offers</label></div></div>
          </div>
          <div class="small text-secondary mt-2">{{ c.email }}</div>
          <button class="btn btn-sm btn-primary mt-2" (click)="save()" [disabled]="busy()">Save</button>
        </div></div>
        <h2 class="h6">Your orders</h2>
        <div class="list-group">
          @for (o of history(); track o.tracking_token) {
            <div class="list-group-item d-flex align-items-center gap-2">
              <div class="me-auto"><div class="fw-semibold">#{{ o.order_number }} · {{ o.created_at | date: 'MMM d, y' }}
                <span class="badge text-bg-light">{{ stage(o.stage) }}</span></div>
                <div class="small text-secondary">{{ o.item_summary }} · {{ o.total_cents | money }}</div></div>
              <a class="btn btn-sm btn-outline-secondary" [routerLink]="['/order', o.store_slug || s.slug, 'track', o.tracking_token]">View</a>
              @if (o.reorder.length) { <button class="btn btn-sm btn-brand" (click)="reorder(o)" data-test="reorder">Reorder</button> }
            </div>
          } @empty { <div class="list-group-item text-secondary small">No orders yet.</div> }
        </div>
      }
    </div>`,
})
export class PortalAccount {
  p = inject(PortalStore);
  private api = inject(PortalApi);
  private toasts = inject(Toasts);
  private router = inject(Router);
  mode = signal<'in' | 'up'>('in');
  busy = signal(false);
  error = signal<string | null>(null);
  history = signal<HistoryOrder[]>([]);
  first = ''; last = ''; email = ''; password = ''; phone = ''; marketing = false;

  ngOnInit() { if (this.p.customer()) this.loadSignedIn(); }

  private loadSignedIn() {
    const c = this.p.customer()!;
    this.first = c.first_name; this.last = c.last_name ?? ''; this.phone = c.phone ?? ''; this.marketing = c.marketing_opt_in;
    this.api.get<HistoryOrder[]>(`/stores/${this.p.slug()}/account/orders`, this.p.auth()).then((h) => this.history.set(h)).catch((e) => this.toasts.error(e));
  }

  async submit() {
    this.busy.set(true);
    this.error.set(null);
    try {
      const r = this.mode() === 'up'
        ? await this.api.post<TokenOut>(`/stores/${this.p.slug()}/account/register`, { email: this.email, password: this.password,
            first_name: this.first, last_name: this.last || null, phone: this.phone || null, marketing_opt_in: this.marketing })
        : await this.api.post<TokenOut>(`/stores/${this.p.slug()}/account/login`, { email: this.email, password: this.password });
      this.p.signIn(r.access_token, r.customer);
      this.password = '';
      this.loadSignedIn();
    } catch (e) { this.error.set(toApiError(e).message); }
    finally { this.busy.set(false); }
  }

  async save() {
    this.busy.set(true);
    try {
      const c = await this.api.patch<CustomerProfile>(`/stores/${this.p.slug()}/account`,
        { first_name: this.first, last_name: this.last || null, phone: this.phone || null, marketing_opt_in: this.marketing }, this.p.auth());
      this.p.customer.set(c);
      this.toasts.success('Saved');
    } catch (e) { this.toasts.error(e); }
    finally { this.busy.set(false); }
  }

  signOut() { this.p.signOut(); this.history.set([]); }
  stage(s: string) { return STAGE_LABEL[s] ?? s; }

  reorder(o: HistoryOrder) {
    let added = 0;
    for (const r of o.reorder) { const line = this.p.line(r); if (line) { this.p.add(line); added++; } }
    this.toasts.success(`Added ${added} item${added === 1 ? '' : 's'} to your order`);
    this.router.navigate(['/order', this.p.slug()]);
  }
}
