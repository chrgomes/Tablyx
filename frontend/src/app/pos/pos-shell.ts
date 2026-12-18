import { Component, HostListener, OnInit, inject, signal } from '@angular/core';
import { Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { toApiError } from '../core/api';
import { PosSession } from '../core/pos-session';
import { PinPad } from '../shared/pin-pad';
import { Toasts } from '../shared/toast';
import { PosStore } from './pos-store';

@Component({
  selector: 'app-pos-shell',
  imports: [RouterOutlet, RouterLink, RouterLinkActive, PinPad],
  template: `
    @if (!session.deviceChecked()) {
      <div class="vh-100 d-flex align-items-center justify-content-center"><span class="spinner-border"></span></div>
    } @else if (!session.device()) {
      <div class="vh-100 d-flex align-items-center justify-content-center bg-body-tertiary p-3">
        <div class="card shadow-sm" style="max-width: 460px">
          <div class="card-body p-4 text-center">
            <i class="bi bi-tablet-landscape display-4 text-secondary"></i>
            <h1 class="h4 mt-2">This device is not a registered terminal</h1>
            <p class="text-secondary">A manager must sign in to the back office on this device and register it under
              <strong>Devices → Register this device</strong>.</p>
            <a class="btn btn-primary" routerLink="/admin/devices">Go to back office</a>
            @if (offline()) { <p class="small text-danger mt-3 mb-0">Cannot reach the server.</p> }
          </div>
        </div>
      </div>
    } @else if (!session.unlocked()) {
      <div class="vh-100 d-flex flex-column align-items-center justify-content-center bg-dark text-light p-3">
        <div class="text-center mb-4">
          <div class="h4 mb-0">{{ session.device()!.restaurant_name }}</div>
          <div class="text-secondary">{{ session.device()!.location_name }} · {{ session.device()!.device.name }}</div>
        </div>
        <div class="bg-body text-body rounded-4 p-4 shadow" style="width: 360px; max-width: 100%">
          <div class="text-center mb-3 fw-semibold">Enter your PIN</div>
          @if (pinError()) { <div class="alert alert-danger py-1 small text-center">{{ pinError() }}</div> }
          <app-pin-pad [busy]="busy()" [error]="!!pinError()" (entered)="unlock($event)" />
        </div>
        <div class="mt-4 small text-secondary">{{ clock() }}</div>
      </div>
    } @else {
      <div class="pos d-flex flex-column vh-100">
        <nav class="navbar navbar-dark bg-dark px-2 py-1 flex-nowrap">
          <span class="navbar-brand me-3 text-truncate">{{ session.device()!.location_name }}</span>
          <div class="btn-group me-auto">
            <a class="btn btn-dark" routerLink="floor" routerLinkActive="active"><i class="bi bi-grid-3x3-gap"></i><span class="d-none d-md-inline ms-1">Floor</span></a>
            <a class="btn btn-dark" routerLink="new" [queryParams]="{ channel: 'takeout' }"><i class="bi bi-bag"></i><span class="d-none d-md-inline ms-1">Takeout</span></a>
            <a class="btn btn-dark" routerLink="orders" routerLinkActive="active"><i class="bi bi-receipt"></i><span class="d-none d-md-inline ms-1">Orders</span></a>
          </div>
          <span class="text-light small me-2 text-truncate"><i class="bi bi-person-circle me-1"></i>{{ session.me()!.display_name || session.me()!.first_name }}</span>
          <button class="btn btn-outline-light" (click)="lock()" aria-label="Lock"><i class="bi bi-lock"></i><span class="d-none d-md-inline ms-1">Lock</span></button>
        </nav>
        <div class="flex-grow-1 overflow-hidden"><router-outlet /></div>
      </div>
    }`,
  styles: `:host { display: block; user-select: none; -webkit-user-select: none; } .pos .btn { min-height: 44px; }`,
})
export class PosShell implements OnInit {
  session = inject(PosSession);
  private store = inject(PosStore);
  private router = inject(Router);
  private toasts = inject(Toasts);
  busy = signal(false);
  pinError = signal<string | null>(null);
  offline = signal(false);
  clock = signal(new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }));

  async ngOnInit() {
    setInterval(() => this.clock.set(new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })), 15000);
    try { await this.session.checkDevice(); } catch { this.offline.set(true); this.session.deviceChecked.set(true); }
  }

  async unlock(pin: string) {
    this.busy.set(true);
    this.pinError.set(null);
    try {
      await this.session.pinLogin(pin);
      await this.store.refreshMenu().catch((e) => this.toasts.error(e));
      if (this.router.url === '/pos' || this.router.url === '/pos/') this.router.navigateByUrl('/pos/floor');
    } catch (e) {
      const err = toApiError(e);
      this.pinError.set(err.message);
      if (err.code === 'device_not_registered' || err.code === 'device_disabled') await this.session.checkDevice();
    } finally {
      this.busy.set(false);
    }
  }

  lock() { this.session.lock(); }

  @HostListener('document:pointerdown') @HostListener('document:keydown')
  activity() { this.session.touch(); }
}
