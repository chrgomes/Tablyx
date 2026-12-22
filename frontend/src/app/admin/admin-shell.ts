import { DatePipe } from '@angular/common';
import { Component, inject, OnInit, signal } from '@angular/core';
import { Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { AdminSession } from '../core/admin-session';
import { BillingBanner } from '../shared/billing-banner';
import { FeedbackButton } from '../shared/feedback-button';
import { Toasts } from '../shared/toast';
import { AdminContext } from './admin-context';

interface NavItem { path: string; icon: string; label: string; perm?: string; feature?: string; query?: Record<string, string>; trucks?: boolean; offline?: boolean; }

@Component({
  selector: 'app-admin-shell',
  imports: [RouterOutlet, RouterLink, RouterLinkActive, FeedbackButton, BillingBanner, DatePipe],
  template: `
    <nav class="navbar navbar-dark bg-dark sticky-top px-3">
      <button class="btn btn-dark d-lg-none me-2" (click)="open.set(!open())" aria-label="Menu"><i class="bi bi-list fs-4"></i></button>
      <a class="navbar-brand me-auto" routerLink="/admin"><i class="bi bi-shop me-2"></i>{{ session.me()?.tenant_name }}</a>
      @if (ctx.locations().length > 1) {
        <select class="form-select form-select-sm w-auto me-2" aria-label="Location"
                [value]="ctx.location()?.id" (change)="ctx.selectLocation($any($event.target).value)">
          @for (l of ctx.locations(); track l.id) { <option [value]="l.id">{{ l.name }}</option> }
        </select>
      }
      @if (!session.support()) {
        <app-feedback-button [me]="session.me()" scope="admin" />
        <a class="btn btn-sm btn-outline-light me-2" routerLink="/pos"><i class="bi bi-tablet-landscape me-1"></i>POS</a>
      }
      <div class="text-light small me-2 d-none d-md-block">{{ session.me()?.first_name }} · {{ session.me()?.role_name }}</div>
      <button class="btn btn-sm btn-outline-light" (click)="logout()" [attr.aria-label]="session.support() ? 'Leave support view' : 'Sign out'"><i class="bi bi-box-arrow-right"></i></button>
    </nav>
    @if (session.me()?.support; as sv) {
      <div class="alert alert-warning rounded-0 border-0 border-bottom mb-0 py-2 small d-flex align-items-center" role="status" data-testid="support-banner">
        <i class="bi bi-eye me-2"></i>
        <span><strong>Support view (read-only)</strong> · {{ sv.staff_name }} · until {{ sv.until | date: 'short' }}.
          Nothing can be changed, and every page viewed is listed for the owner.</span>
      </div>
    }
    <app-billing-banner [me]="session.me()" [link]="session.has('subscription.manage')" />
    <div class="d-flex">
      <aside class="sidebar bg-body-tertiary border-end" [class.open]="open()">
        <ul class="nav nav-pills flex-column p-2 gap-1">
          @for (n of visibleNav(); track n.label) {
            <li class="nav-item">
              <a class="nav-link" [routerLink]="n.path" [queryParams]="n.query ?? {}" routerLinkActive="active" [routerLinkActiveOptions]="n.path === '/admin' || n.query ? exactOpts : subsetOpts"
                 (click)="open.set(false)"><i class="bi me-2" [class]="n.icon"></i>{{ n.label }}</a>
            </li>
          }
        </ul>
      </aside>
      <main class="flex-grow-1 p-3 p-lg-4 min-w-0">
        @if (ready()) { <router-outlet /> } @else { <div class="text-center p-5"><span class="spinner-border"></span></div> }
      </main>
    </div>`,
  styles: `
    .sidebar { width: 240px; min-height: calc(100vh - 56px); flex-shrink: 0; }
    @media (max-width: 991.98px) {
      .sidebar { position: fixed; z-index: 1030; top: 56px; bottom: 0; left: -260px; transition: left .2s; overflow-y: auto; }
      .sidebar.open { left: 0; box-shadow: 0 0 24px rgba(0,0,0,.2); }
    }
    .min-w-0 { min-width: 0; }`,
})
export class AdminShell implements OnInit {
  session = inject(AdminSession);
  ctx = inject(AdminContext);
  private router = inject(Router);
  private toasts = inject(Toasts);
  open = signal(false);
  ready = signal(false);
  nav: NavItem[] = [
    { path: '/admin', icon: 'bi-speedometer2', label: 'Today' },
    { path: '/admin/reports', icon: 'bi-graph-up', label: 'Reports', perm: 'analytics.view' },
    { path: '/admin/insights', icon: 'bi-lightbulb', label: 'Insights & forecasts', perm: 'analytics.view', feature: 'advanced_analytics' },
    { path: '/admin/alerts', icon: 'bi-bell', label: 'Alerts', perm: 'analytics.view', feature: 'advanced_analytics' },
    { path: '/admin/analytics-settings', icon: 'bi-sliders', label: 'Analytics settings', perm: 'analytics.view' },
    { path: '/admin/orders', icon: 'bi-receipt', label: 'Orders' },
    { path: '/admin/transactions', icon: 'bi-cash-coin', label: 'Transactions', perm: 'payments.view' },
    { path: '/admin/gift-cards', icon: 'bi-gift', label: 'Gift cards', perm: 'payments.view' },
    { path: '/admin/kitchen-performance', icon: 'bi-stopwatch', label: 'Kitchen performance', perm: 'kitchen.manage' },
    { path: '/admin/menus', icon: 'bi-journal-text', label: 'Menus', perm: 'menu.manage' },
    { path: '/admin/products', icon: 'bi-egg-fried', label: 'Products', perm: 'menu.manage' },
    { path: '/admin/modifiers', icon: 'bi-ui-checks', label: 'Modifiers', perm: 'menu.manage' },
    { path: '/admin/catering', icon: 'bi-box2-heart', label: 'Catering', perm: 'catering.manage' },
    { path: '/admin/inventory', icon: 'bi-box-seam', label: 'Inventory', perm: 'inventory.count' },
    { path: '/admin/customers', icon: 'bi-person-heart', label: 'Customers', perm: 'customers.manage' },
    { path: '/admin/staff', icon: 'bi-person-badge', label: 'Staff & time', perm: 'staff.manage' },
    { path: '/admin/staff', icon: 'bi-safe', label: 'Cash drawers', perm: 'cash.manage', query: { tab: 'drawers' } },
    { path: '/admin/stops', icon: 'bi-truck', label: 'Stops', perm: 'locations.manage', trucks: true },
    { path: '/admin/offline', icon: 'bi-cloud-slash', label: 'Offline tablet', perm: 'devices.manage', offline: true },
    { path: '/admin/online', icon: 'bi-globe', label: 'Online ordering', perm: 'online.manage' },
    { path: '/admin/kitchen', icon: 'bi-fire', label: 'Kitchen & printers', perm: 'kitchen.manage' },
    { path: '/admin/tables', icon: 'bi-grid-3x3-gap', label: 'Floor & tables', perm: 'tables.manage' },
    { path: '/admin/employees', icon: 'bi-people', label: 'Employees', perm: 'employees.manage' },
    { path: '/admin/roles', icon: 'bi-shield-lock', label: 'Roles', perm: 'roles.manage' },
    { path: '/admin/payments', icon: 'bi-credit-card', label: 'Payments', perm: 'payments.view' },
    { path: '/admin/devices', icon: 'bi-tablet', label: 'Devices', perm: 'devices.manage' },
    { path: '/admin/locations', icon: 'bi-geo-alt', label: 'Locations & taxes' },
    { path: '/admin/business', icon: 'bi-building', label: 'Business' },
    { path: '/admin/plan', icon: 'bi-stars', label: 'Plan & limits' },
    { path: '/admin/billing', icon: 'bi-receipt-cutoff', label: 'Billing', perm: 'subscription.manage' },
    { path: '/admin/support-access', icon: 'bi-life-preserver', label: 'Support access', perm: 'support.grant' },
    { path: '/admin/audit', icon: 'bi-clock-history', label: 'Audit log', perm: 'audit.view' },
  ];
  exactOpts = { paths: 'exact', queryParams: 'subset', fragment: 'ignored', matrixParams: 'ignored' } as const;
  subsetOpts = { paths: 'subset', queryParams: 'ignored', fragment: 'ignored', matrixParams: 'ignored' } as const;
  visibleNav = () => this.nav.filter((n) => (!n.perm || this.session.has(n.perm)) && (!n.feature || this.session.hasFeature(n.feature))
    && (!n.trucks || this.ctx.locations().some((l) => l.truck_stops))  // Stops: only for a business with a truck
    && (!n.offline || this.ctx.locations().some((l) => l.offline_cash && l.counter_mode)));

  async ngOnInit() {
    try { await this.ctx.load(); } catch (e) { this.toasts.error(e); }
    this.ready.set(true);
  }

  async logout() {
    if (this.session.support()) { this.session.endSupport(); this.ctx.reset(); this.router.navigateByUrl('/admin/support'); return; }
    await this.session.logout();
    this.ctx.reset();
    this.router.navigateByUrl('/admin/login');
  }
}
