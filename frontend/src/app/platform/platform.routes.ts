import { Routes } from '@angular/router';
import { platformGuard } from '../core/guards';
import { PlatformShell } from './platform-shell';

/** Tablyx platform portal (Phase 8a): Tablyx staff only, separate accounts and sign-in from restaurants. */
export const PLATFORM_ROUTES: Routes = [
  { path: 'login', loadComponent: () => import('./platform-login').then((m) => m.PlatformLoginPage) },
  {
    path: '', component: PlatformShell, canActivate: [platformGuard], children: [
      { path: '', loadComponent: () => import('./pages/home').then((m) => m.PlatformHomePage) },
      { path: 'tenants', loadComponent: () => import('./pages/tenants').then((m) => m.TenantsPage) },
      { path: 'tenants/new', loadComponent: () => import('./pages/onboard').then((m) => m.OnboardPage) },
      { path: 'tenants/:id', loadComponent: () => import('./pages/tenant').then((m) => m.TenantPage) },
      { path: 'invites', loadComponent: () => import('./pages/invites').then((m) => m.InvitesPage) },
      { path: 'feedback', loadComponent: () => import('./pages/feedback').then((m) => m.FeedbackPage) },
      { path: 'invoices', loadComponent: () => import('./pages/invoices').then((m) => m.PlatformInvoicesPage) },
      { path: 'reports', loadComponent: () => import('./pages/reports').then((m) => m.PlatformReportsPage) },
      { path: 'support', loadComponent: () => import('./pages/support').then((m) => m.PlatformSupportPage) },
      { path: 'plans', loadComponent: () => import('./pages/plans').then((m) => m.PlansPage) },
      { path: 'staff', loadComponent: () => import('./pages/staff').then((m) => m.PlatformStaffPage) },
      { path: 'audit', loadComponent: () => import('./pages/audit').then((m) => m.PlatformAuditPage) },
      { path: 'account', loadComponent: () => import('./pages/account').then((m) => m.PlatformAccountPage) },
    ],
  },
];
