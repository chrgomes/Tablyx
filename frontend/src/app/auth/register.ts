import { DatePipe } from '@angular/common';
import { Component, inject, input, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { Api, toApiError } from '../core/api';
import { AdminSession } from '../core/admin-session';
import { BUSINESS_TYPES, BusinessType, PROVINCES } from '../core/models';

@Component({
  selector: 'app-register',
  imports: [FormsModule, RouterLink, DatePipe],
  template: `
    <div class="auth-page py-5">
      <div class="mx-auto px-3" style="max-width: 672px">
      <img class="auth-logo" src="brand/tablyx-logo.png" alt="Tablyx">
      <div class="card shadow">
        <div class="card-body p-4">
          <h1 class="h4">Create your Tablyx account</h1>
          @if (checking()) { <div class="text-center p-4"><span class="spinner-border"></span></div> }
          @else if (!inv() && inviteOnly()) {
            <div class="alert alert-info mt-3 mb-0" data-testid="invite-only"><strong>Tablyx is in beta.</strong> Sign-up is by invitation for now.
              @if (inviteError()) { <div class="mt-1">{{ inviteError() }}</div> }
              <div class="mt-1">If you were sent an invite link, open it to sign up. To join the beta, contact the Tablyx team.</div></div>
          } @else {
          @if (inv(); as i) {
            <div class="alert alert-warning border-0 bg-brand-2 text-white" data-testid="beta-terms"><i class="bi bi-stars me-1"></i>
              <strong>You're invited to the Tablyx beta.</strong> Your restaurant gets the {{ i.plan_name }} plan free until
              {{ i.free_until | date: 'longDate' }}. We'll ask what you think along the way: there is a "Send feedback" button in the app.</div>
          } @else { <p class="text-secondary">Start with one business and location. You can add more later.</p> }
          @if (error()) { <div class="alert alert-danger py-2">{{ error() }}</div> }
          <form (ngSubmit)="submit()" #f="ngForm">
            <h2 class="h6 text-uppercase text-secondary mt-3" id="bt-label">What kind of business?</h2>
            <div class="row g-2 mb-1" role="radiogroup" aria-labelledby="bt-label" data-testid="business-types">
              @for (b of businessTypes; track b.value) {
                <div class="col-6 col-md-3">
                  <input type="radio" class="btn-check" name="business_type" [id]="'bt-' + b.value" [value]="b.value" [(ngModel)]="m.business_type">
                  <label class="btn btn-outline-secondary w-100 h-100 text-start p-2" [for]="'bt-' + b.value">
                    <i class="bi fs-4 d-block" [class]="b.icon"></i><span class="fw-semibold d-block">{{ b.label }}</span>
                    <span class="small opacity-75">{{ b.hint }}</span></label>
                </div>
              }
            </div>
            <div class="form-text mb-2">This sets up your screens to suit. You can change it, or any setting it turns on, later in the location's settings.
              @if (m.business_type === 'food_cart' && !inv()) { Food carts and stands start on the <strong>Solo</strong> plan ($39 a month). }</div>
            <h2 class="h6 text-uppercase text-secondary mt-3">Business</h2>
            <div class="row g-3">
              <div class="col-md-6"><label class="form-label" for="co">Company name</label>
                <input id="co" class="form-control" name="company_name" [(ngModel)]="m.company_name" required maxlength="200"></div>
              <div class="col-md-6"><label class="form-label" for="rn">{{ m.business_type === 'restaurant' ? 'Restaurant' : 'Business' }} name</label>
                <input id="rn" class="form-control" name="restaurant_name" [(ngModel)]="m.restaurant_name" required maxlength="200"></div>
            </div>
            <h2 class="h6 text-uppercase text-secondary mt-4">First location</h2>
            <div class="row g-3">
              <div class="col-md-6"><label class="form-label" for="ln">Location name</label>
                <input id="ln" class="form-control" name="location_name" [(ngModel)]="m.location_name" required placeholder="e.g. Downtown"></div>
              <div class="col-md-6"><label class="form-label" for="pv">Province / territory</label>
                <select id="pv" class="form-select" name="province" [(ngModel)]="m.province" required>
                  @for (p of provinces; track p[0]) { <option [value]="p[0]">{{ p[1] }}</option> }
                </select></div>
              <div class="col-md-8"><label class="form-label" for="ad">Street address</label>
                <input id="ad" class="form-control" name="address_line1" [(ngModel)]="m.address_line1"></div>
              <div class="col-md-4"><label class="form-label" for="pc">Postal code</label>
                <input id="pc" class="form-control" name="postal_code" [(ngModel)]="m.postal_code" maxlength="10"></div>
              <div class="col-md-6"><label class="form-label" for="ci">City</label>
                <input id="ci" class="form-control" name="city" [(ngModel)]="m.city"></div>
              <div class="col-md-6"><label class="form-label" for="tz">Time zone</label>
                <select id="tz" class="form-select" name="timezone" [(ngModel)]="m.timezone">
                  @for (z of zones; track z) { <option [value]="z">{{ z }}</option> }
                </select></div>
            </div>
            <h2 class="h6 text-uppercase text-secondary mt-4">Owner account</h2>
            <div class="row g-3">
              <div class="col-md-6"><label class="form-label" for="fn">First name</label>
                <input id="fn" class="form-control" name="owner_first_name" [(ngModel)]="m.owner_first_name" required></div>
              <div class="col-md-6"><label class="form-label" for="lnm">Last name</label>
                <input id="lnm" class="form-control" name="owner_last_name" [(ngModel)]="m.owner_last_name"></div>
              <div class="col-md-6"><label class="form-label" for="em">Email</label>
                <input id="em" class="form-control" type="email" name="email" [(ngModel)]="m.email" required autocomplete="username" [readonly]="!!inv()?.email">
                @if (inv()?.email) { <div class="form-text">This invite is for this email.</div> }</div>
              <div class="col-md-6"><label class="form-label" for="pw">Password</label>
                <input id="pw" class="form-control" type="password" name="password" [(ngModel)]="m.password" required minlength="10" autocomplete="new-password">
                <div class="form-text">At least 10 characters.</div></div>
            </div>
            <p class="small text-secondary mt-4">Default sales taxes for your province are set up automatically and marked
              <em>needs review</em>. Confirm them with your accountant before you start selling.</p>
            <button class="btn btn-brand w-100" [disabled]="busy() || f.invalid">Create account</button>
          </form>
          }
          <p class="text-center mt-3 mb-0 small">Already registered? <a routerLink="/admin/login">Sign in</a></p>
        </div>
      </div>
      </div>
    </div>`,
})
export class RegisterPage implements OnInit {
  private session = inject(AdminSession);
  private api = inject(Api).anon;
  /** ?invite= from the beta invite link (Phase 8a.1). */
  invite = input<string | undefined>();
  inv = signal<InviteInfo | null>(null);
  checking = signal(false);
  inviteError = signal<string | null>(null);
  /** Sign-up is invitation-only while in beta (the server's signup_mode; it also enforces it). */
  inviteOnly = signal(false);
  private router = inject(Router);
  provinces = Object.entries(PROVINCES);
  zones = ['America/St_Johns', 'America/Halifax', 'America/Moncton', 'America/Toronto', 'America/Winnipeg',
    'America/Regina', 'America/Edmonton', 'America/Vancouver', 'America/Whitehorse', 'America/Yellowknife', 'America/Iqaluit'];
  m = { company_name: '', restaurant_name: '', location_name: '', province: 'ON', address_line1: '', postal_code: '', city: '',
    timezone: 'America/Toronto', owner_first_name: '', owner_last_name: '', email: '', password: '', business_type: 'restaurant' as BusinessType };
  businessTypes = BUSINESS_TYPES;
  busy = signal(false);
  error = signal<string | null>(null);

  async ngOnInit() {
    const token = this.invite();
    this.checking.set(true);
    try {
      if (!token) {
        this.inviteOnly.set((await this.api.get<{ mode: string }>('/auth/signup')).mode === 'invite');
        return;
      }
      const i = await this.api.get<InviteInfo>(`/auth/invites/${encodeURIComponent(token)}`);
      this.inv.set(i);
      if (i.email) this.m.email = i.email;
    } catch (e) {
      this.inviteOnly.set(true);
      this.inviteError.set(toApiError(e).message);
    } finally {
      this.checking.set(false);
    }
  }

  async submit() {
    this.busy.set(true);
    this.error.set(null);
    try {
      await this.session.register({ ...this.m, invite: this.invite() || null });
      this.router.navigateByUrl('/admin');
    } catch (e) {
      const err = toApiError(e);
      if (err.code === 'invite_required') { this.inviteOnly.set(true); this.inv.set(null); }
      this.error.set(err.code === 'validation_error' ? 'Please check the highlighted fields.' : err.message);
    } finally {
      this.busy.set(false);
    }
  }
}

interface InviteInfo { email: string | null; plan_code: string; plan_name: string; free_until: string; expires_at: string; }
