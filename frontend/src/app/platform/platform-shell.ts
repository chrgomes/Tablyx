import { Component, inject, signal } from '@angular/core';
import { Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { PlatformSession } from '../core/platform-session';

interface NavItem { path: string; icon: string; label: string; perm?: string; exact?: boolean; }

/** Platform portal frame: navy bar with the Tablyx logo, navy sidebar, orange active item. */
@Component({
  selector: 'app-platform-shell',
  imports: [RouterOutlet, RouterLink, RouterLinkActive],
  template: `
    <nav class="navbar bg-brand sticky-top px-3" data-bs-theme="dark">
      <button class="btn btn-link text-white d-lg-none me-2 p-0" (click)="open.set(!open())" aria-label="Menu"><i class="bi bi-list fs-3"></i></button>
      <a class="navbar-brand d-flex align-items-center me-auto py-0" routerLink="/platform">
        <img src="brand/tablyx-logo.png" alt="Tablyx" height="28"><span class="platform-tag ms-2">Platform</span>
      </a>
      <a class="text-white-50 small me-3 d-none d-md-block text-decoration-none" routerLink="/platform/account">
        <i class="bi bi-person-circle me-1"></i>{{ session.me()?.name }} · {{ session.me()?.role }}</a>
      <button class="btn btn-sm btn-outline-light" (click)="logout()" aria-label="Sign out"><i class="bi bi-box-arrow-right"></i></button>
    </nav>
    <div class="d-flex">
      <aside class="sidebar bg-brand-2" [class.open]="open()">
        <ul class="nav flex-column p-2 gap-1">
          @for (n of visible(); track n.path) {
            <li class="nav-item">
              <a class="nav-link" [routerLink]="n.path" routerLinkActive="active" [routerLinkActiveOptions]="{ exact: !!n.exact }"
                 (click)="open.set(false)"><i class="bi me-2" [class]="n.icon"></i>{{ n.label }}</a>
            </li>
          }
        </ul>
      </aside>
      <main class="flex-grow-1 p-3 p-lg-4 min-w-0 bg-body-tertiary"><router-outlet /></main>
    </div>`,
  styles: `
    .platform-tag { color: var(--tx-orange); font-size: .75rem; font-weight: 600; letter-spacing: .15em; text-transform: uppercase; }
    .sidebar { width: 220px; min-height: calc(100vh - 56px); flex-shrink: 0; }
    .sidebar .nav-link { color: rgba(255,255,255,.75); border-radius: .375rem; }
    .sidebar .nav-link:hover { color: #fff; background: rgba(255,255,255,.06); }
    .sidebar .nav-link.active { color: var(--tx-navy); background: var(--tx-orange); font-weight: 600; }
    main { min-height: calc(100vh - 56px); }
    @media (max-width: 991.98px) {
      .sidebar { position: fixed; z-index: 1030; top: 56px; bottom: 0; left: -240px; transition: left .2s; overflow-y: auto; }
      .sidebar.open { left: 0; box-shadow: 0 0 24px rgba(0,0,0,.3); }
    }
    .min-w-0 { min-width: 0; }`,
})
export class PlatformShell {
  session = inject(PlatformSession);
  private router = inject(Router);
  open = signal(false);
  nav: NavItem[] = [
    { path: '/platform', icon: 'bi-house', label: 'Home', exact: true },
    { path: '/platform/tenants', icon: 'bi-shop', label: 'Restaurants' },
    { path: '/platform/invites', icon: 'bi-envelope-paper', label: 'Beta invites', perm: 'invites.manage' },
    { path: '/platform/feedback', icon: 'bi-chat-left-text', label: 'Feedback' },
    { path: '/platform/invoices', icon: 'bi-receipt-cutoff', label: 'Invoices' },
    { path: '/platform/reports', icon: 'bi-bar-chart-line', label: 'Usage & reports', perm: 'reports.view' },
    { path: '/platform/support', icon: 'bi-life-preserver', label: 'Support access', perm: 'support.access' },
    { path: '/platform/plans', icon: 'bi-stars', label: 'Plans' },
    { path: '/platform/staff', icon: 'bi-people', label: 'Platform staff', perm: 'staff.manage' },
    { path: '/platform/audit', icon: 'bi-clock-history', label: 'Audit log', perm: 'audit.view' },
    { path: '/platform/account', icon: 'bi-person-lock', label: 'My account' },
  ];
  visible = () => this.nav.filter((n) => !n.perm || this.session.can(n.perm));

  async logout() {
    await this.session.logout();
    this.router.navigateByUrl('/platform/login');
  }
}
