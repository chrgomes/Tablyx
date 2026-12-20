import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { Api } from '../../core/api';
import { PlatformSession } from '../../core/platform-session';
import { Toasts } from '../../shared/toast';

/** The signed-in platform user's own account: change password (signs out every session). */
@Component({
  selector: 'app-platform-account',
  imports: [FormsModule],
  template: `
    <h1 class="h4 mb-3">My account</h1>
    <div class="card mb-3" style="max-width: 520px"><div class="card-body small">
      <div><strong>{{ session.me()?.name }}</strong> · {{ session.me()?.email }}</div>
      <div class="text-secondary text-capitalize">Role: {{ session.me()?.role }}</div>
    </div></div>
    <form class="card" style="max-width: 520px" (ngSubmit)="change()" #f="ngForm"><div class="card-body">
      <h2 class="h6">Change password</h2>
      <div class="mb-2"><label class="form-label small" for="cp">Current password</label>
        <input id="cp" class="form-control" type="password" name="current" [(ngModel)]="current" required autocomplete="current-password"></div>
      <div class="mb-3"><label class="form-label small" for="np">New password</label>
        <input id="np" class="form-control" type="password" name="new" [(ngModel)]="next" required minlength="12" autocomplete="new-password">
        <div class="form-text">At least 12 characters. You will be signed out everywhere and sign in again.</div></div>
      <button class="btn btn-brand" [disabled]="busy() || f.invalid">Change password</button>
    </div></form>`,
})
export class PlatformAccountPage {
  session = inject(PlatformSession);
  private api = inject(Api).platform;
  private toasts = inject(Toasts);
  private router = inject(Router);
  busy = signal(false);
  current = ''; next = '';

  async change() {
    this.busy.set(true);
    try {
      await this.api.post('/platform/auth/password', { current_password: this.current, new_password: this.next });
      this.session.clear();
      this.toasts.success('Password changed. Sign in again.');
      this.router.navigateByUrl('/platform/login');
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }
}
