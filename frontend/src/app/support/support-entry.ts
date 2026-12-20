import { Component, inject, OnInit, signal } from '@angular/core';
import { Router } from '@angular/router';
import { AdminSession } from '../core/admin-session';
import { toApiError } from '../core/api';

/** Phase 8c: opens a support view from the portal. The token arrives in the URL fragment (never sent to a server or
 *  kept in history), lives only in memory, and ends with the owner's grant. Also the page shown when it has ended. */
@Component({
  selector: 'app-support-entry',
  template: `
    <div class="container py-5" style="max-width: 560px">
      <div class="card shadow-sm"><div class="card-body p-4 text-center">
        @if (working()) {
          <span class="spinner-border"></span><p class="mt-3 mb-0">Opening the support view…</p>
        } @else {
          <i class="bi bi-shield-lock fs-1 text-secondary"></i>
          <h1 class="h4 mt-2" data-testid="support-ended">Support view ended</h1>
          <p class="text-secondary mb-0">{{ message() }}</p>
          <p class="small text-secondary mt-3 mb-0">Open it again from the restaurant's page in the Tablyx portal while the
            owner's support access is active.</p>
        }
      </div></div>
    </div>`,
})
export class SupportEntryPage implements OnInit {
  private session = inject(AdminSession);
  private router = inject(Router);
  working = signal(false);
  message = signal('The owner ended support access, it expired, or this session reached its hour.');

  async ngOnInit() {
    const token = new URLSearchParams(location.hash.slice(1)).get('token') ?? location.hash.slice(1);
    if (!token) return;
    history.replaceState(null, '', location.pathname);  // the token leaves the address bar at once
    this.working.set(true);
    try {
      await this.session.startSupport(token);
      await this.router.navigateByUrl('/admin', { replaceUrl: true });
    } catch (e) {
      this.message.set(toApiError(e).message);
      this.working.set(false);
    }
  }
}
