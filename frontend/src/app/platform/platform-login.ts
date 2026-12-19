import { Component, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { toApiError } from '../core/api';
import { PlatformLogin, PlatformSession } from '../core/platform-session';

type Step = 'password' | 'setup' | 'code' | 'recover' | 'codes';

/** Platform sign-in: password, then a code from an authenticator app. The first sign-in sets the app up and shows ten
 *  one-time recovery codes, once. */
@Component({
  selector: 'app-platform-login',
  imports: [FormsModule],
  template: `
    <div class="auth-page d-flex align-items-center py-5">
      <div class="mx-auto px-3" style="width: 100%; max-width: 440px">
        <img class="auth-logo mb-2" src="brand/tablyx-logo.png" alt="Tablyx">
        <p class="auth-tagline text-center small text-uppercase mb-4" style="letter-spacing: .15em">Platform</p>
        <div class="card shadow">
          <div class="card-body p-4">
            @if (error()) { <div class="alert alert-danger py-2" data-testid="error">{{ error() }}</div> }
            @switch (step()) {
              @case ('password') {
                <h1 class="h5 mb-3">Tablyx staff sign-in</h1>
                <form (ngSubmit)="password()" #f="ngForm">
                  <div class="mb-3"><label class="form-label" for="pe">Email</label>
                    <input id="pe" class="form-control" type="email" name="email" [(ngModel)]="email" required autocomplete="username" autofocus></div>
                  <div class="mb-3"><label class="form-label" for="pp">Password</label>
                    <input id="pp" class="form-control" type="password" name="password" [(ngModel)]="pass" required autocomplete="current-password"></div>
                  <button class="btn btn-brand w-100" [disabled]="busy() || f.invalid">Continue</button>
                </form>
              }
              @case ('setup') {
                <h1 class="h5">Set up two-step sign-in</h1>
                <p class="small text-secondary">Scan this code with an authenticator app (Google Authenticator, Microsoft Authenticator, 1Password...),
                  then type the 6-digit code it shows.</p>
                @if (qr()) { <img class="d-block mx-auto mb-2" [src]="qr()" alt="QR code for the authenticator app" width="200" height="200"> }
                <p class="small text-center">Cannot scan? Enter this key: <code class="user-select-all" data-testid="totp-secret">{{ challenge()?.secret }}</code></p>
                <form (ngSubmit)="code('setup')" #f="ngForm">
                  <label class="form-label" for="sc">Code from the app</label>
                  <input id="sc" class="form-control form-control-lg text-center mb-3" name="code" [(ngModel)]="otp" required
                         inputmode="numeric" autocomplete="one-time-code" pattern="[0-9 ]{6,7}" maxlength="7" autofocus>
                  <button class="btn btn-brand w-100" [disabled]="busy() || f.invalid">Confirm</button>
                </form>
              }
              @case ('code') {
                <h1 class="h5">Enter your code</h1>
                <p class="small text-secondary">Open your authenticator app and type the 6-digit code for Tablyx.</p>
                <form (ngSubmit)="code('verify')" #f="ngForm">
                  <input class="form-control form-control-lg text-center mb-3" name="code" [(ngModel)]="otp" required aria-label="Code"
                         inputmode="numeric" autocomplete="one-time-code" pattern="[0-9 ]{6,7}" maxlength="7" autofocus>
                  <button class="btn btn-brand w-100" [disabled]="busy() || f.invalid">Sign in</button>
                </form>
                <button class="btn btn-link btn-sm w-100 mt-2 text-brand" (click)="go('recover')">Lost your phone? Use a recovery code</button>
              }
              @case ('recover') {
                <h1 class="h5">Use a recovery code</h1>
                <p class="small text-secondary">Each recovery code works once. Ask a platform owner to reset two-step sign-in if you have none left.</p>
                <form (ngSubmit)="code('recover')" #f="ngForm">
                  <input class="form-control text-center mb-3" name="code" [(ngModel)]="otp" required aria-label="Recovery code" autocomplete="off" autofocus>
                  <button class="btn btn-brand w-100" [disabled]="busy() || f.invalid">Sign in</button>
                </form>
                <button class="btn btn-link btn-sm w-100 mt-2 text-brand" (click)="go('code')">Back to the app code</button>
              }
              @case ('codes') {
                <h1 class="h5">Save your recovery codes</h1>
                <p class="small">If you lose your phone, each of these lets you sign in once. <strong>They are shown only now.</strong>
                  Keep them in a password manager.</p>
                <ul class="list-unstyled font-monospace row row-cols-2 g-1 mb-3 user-select-all" data-testid="recovery-codes">
                  @for (c of recovery(); track c) { <li class="col">{{ c }}</li> }
                </ul>
                <div class="d-flex gap-2">
                  <button class="btn btn-outline-brand" (click)="copy()"><i class="bi bi-clipboard me-1"></i>Copy</button>
                  <button class="btn btn-brand flex-grow-1" (click)="enter()">I have saved them</button>
                </div>
              }
            }
            @if (step() !== 'password' && step() !== 'codes') {
              <button class="btn btn-link btn-sm w-100 text-secondary" (click)="restart()">Start again</button>
            }
          </div>
        </div>
        <p class="auth-tagline text-center small mt-3 mb-0">For Tablyx staff only. Every action is recorded.</p>
      </div>
    </div>`,
})
export class PlatformLoginPage {
  private session = inject(PlatformSession);
  private router = inject(Router);
  next = input<string>();
  step = signal<Step>('password');
  busy = signal(false);
  error = signal<string | null>(null);
  challenge = signal<PlatformLogin | null>(null);
  qr = signal<string | null>(null);
  recovery = signal<string[]>([]);
  email = '';
  pass = '';
  otp = '';

  go(s: Step) { this.otp = ''; this.error.set(null); this.step.set(s); }
  restart() { this.challenge.set(null); this.qr.set(null); this.pass = ''; this.go('password'); }

  async password() {
    await this.run(async () => {
      const c = await this.session.login(this.email, this.pass);
      this.pass = '';
      this.challenge.set(c);
      this.qr.set(c.qr_image);
      this.go(c.status === 'setup_required' ? 'setup' : 'code');
    });
  }

  async code(kind: 'setup' | 'verify' | 'recover') {
    const c = this.challenge();
    if (!c) return this.restart();
    await this.run(async () => {
      const codes = await this.session.complete(kind, c.challenge_token, this.otp.replace(/\s/g, ''));
      this.challenge.set(null);
      if (codes?.length) { this.recovery.set(codes); this.go('codes'); } else this.enter();
    }, () => (this.otp = ''));
  }

  copy() { void navigator.clipboard?.writeText(this.recovery().join('\n')); }

  enter() {
    this.recovery.set([]);
    const next = this.next();
    this.router.navigateByUrl(next && next.startsWith('/platform') ? next : '/platform');
  }

  private async run(fn: () => Promise<void>, onError?: () => void) {
    this.busy.set(true);
    this.error.set(null);
    try { await fn(); } catch (e) {
      const err = toApiError(e);
      // an expired challenge (5 minutes) starts over at the password
      if (err.code === 'challenge_expired' || err.code === 'invalid_token') { this.restart(); }
      this.error.set(err.message);
      onError?.();
    } finally { this.busy.set(false); }
  }
}
