import { Component, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { toApiError } from '../core/api';
import { AdminSession } from '../core/admin-session';

@Component({
  selector: 'app-login',
  imports: [FormsModule, RouterLink],
  template: `
    <div class="auth-page d-flex align-items-center py-5">
      <div class="mx-auto px-3" style="width: 100%; max-width: 420px">
        <img class="auth-logo" src="brand/tablyx-logo.png" alt="Tablyx">
      <div class="card shadow">
        <div class="card-body p-4">
          <h1 class="h4 mb-4">Sign in to your restaurant</h1>
          @if (error()) { <div class="alert alert-danger py-2">{{ error() }}</div> }
          <form (ngSubmit)="submit()" #f="ngForm">
            <div class="mb-3">
              <label class="form-label" for="email">Email</label>
              <input id="email" class="form-control" type="email" name="email" [(ngModel)]="email" required autocomplete="username" autofocus>
            </div>
            <div class="mb-3">
              <label class="form-label" for="password">Password</label>
              <input id="password" class="form-control" type="password" name="password" [(ngModel)]="password" required autocomplete="current-password">
            </div>
            <button class="btn btn-brand w-100" [disabled]="busy() || f.invalid">
              @if (busy()) { <span class="spinner-border spinner-border-sm me-1"></span> } Sign in
            </button>
          </form>
          <p class="text-center mt-3 mb-0 small">New restaurant? <a routerLink="/admin/register">Create an account</a></p>
        </div>
      </div>
      <p class="auth-tagline text-center small mt-3 mb-0">Point of sale for Canadian restaurants</p>
      </div>
    </div>`,
})
export class LoginPage {
  private session = inject(AdminSession);
  private router = inject(Router);
  next = input<string>();
  email = '';
  password = '';
  busy = signal(false);
  error = signal<string | null>(null);

  async submit() {
    this.busy.set(true);
    this.error.set(null);
    try {
      await this.session.login(this.email, this.password);
      const next = this.next();
      this.router.navigateByUrl(next && next.startsWith('/') && !next.startsWith('//') ? next : '/admin');
    } catch (e) {
      this.error.set(toApiError(e).message);
    } finally {
      this.busy.set(false);
    }
  }
}
