import { Routes } from '@angular/router';
import { PortalShell } from './portal-shell';

/** Customer ordering portal. Temporary address /order/<slug>; a subdomain or custom domain comes with Phase 8. */
export const PORTAL_ROUTES: Routes = [
  // catering requests work whether or not regular online ordering is on, so outside the ordering frame
  { path: ':slug/catering', loadComponent: () => import('./catering-request').then((m) => m.CateringRequestPage) },
  {
  path: ':slug', component: PortalShell, children: [
    { path: '', pathMatch: 'full', loadComponent: () => import('./menu-page').then((m) => m.PortalMenu) },
    { path: 'checkout', loadComponent: () => import('./checkout-page').then((m) => m.PortalCheckout) },
    { path: 'track/:token', loadComponent: () => import('./track-page').then((m) => m.PortalTrack) },
    { path: 'account', loadComponent: () => import('./account-page').then((m) => m.PortalAccount) },
  ],
  },
];
