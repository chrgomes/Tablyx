import { Routes } from '@angular/router';
import { adminGuard, guestGuard } from './core/guards';

/** One PWA, separate experiences: each area is a lazily-loaded shell sharing core + shared code.
 *  /kds is the kitchen display and /board the customer pickup board (both device-authenticated).
 *  /order/:slug is the customer ordering portal and /t/:token QR-code table ordering (no staff session).
 *  /platform is the Tablyx staff portal (Phase 8: tenants, plans, limits), with its own accounts and sign-in. */
export const routes: Routes = [
  { path: '', pathMatch: 'full', loadComponent: () => import('./home').then((m) => m.Home) },
  { path: 'admin/login', canActivate: [guestGuard], loadComponent: () => import('./auth/login').then((m) => m.LoginPage) },
  { path: 'admin/register', canActivate: [guestGuard], loadComponent: () => import('./auth/register').then((m) => m.RegisterPage) },
  { path: 'admin/support', loadComponent: () => import('./support/support-entry').then((m) => m.SupportEntryPage) },
  { path: 'admin', canActivate: [adminGuard], loadChildren: () => import('./admin/admin.routes').then((m) => m.ADMIN_ROUTES) },
  { path: 'platform', loadChildren: () => import('./platform/platform.routes').then((m) => m.PLATFORM_ROUTES) },
  { path: 'pos', loadChildren: () => import('./pos/pos.routes').then((m) => m.POS_ROUTES) },
  { path: 'kds', loadComponent: () => import('./kds/kds-page').then((m) => m.KdsPage) },
  // the expo screen is the same app; the device's role (Expo display) decides what it shows
  { path: 'expo', loadComponent: () => import('./kds/kds-page').then((m) => m.KdsPage) },
  // so is the takeout screen (Takeout display: pickup and delivery orders only)
  { path: 'takeout', loadComponent: () => import('./kds/kds-page').then((m) => m.KdsPage) },
  { path: 'board', loadComponent: () => import('./board/board-page').then((m) => m.BoardPage) },
  // the customer display at the counter (a paired screen, or a second window on the POS for a second monitor)
  { path: 'display', loadComponent: () => import('./board/customer-display').then((m) => m.CustomerDisplayPage) },
  { path: 'order', loadChildren: () => import('./portal/portal.routes').then((m) => m.PORTAL_ROUTES) },
  { path: 'catering/:token', loadComponent: () => import('./portal/catering-quote').then((m) => m.CateringQuotePage) },
  { path: 'r/:token', loadComponent: () => import('./portal/receipt-page').then((m) => m.ReceiptPage) },
  { path: 't/:token', loadComponent: () => import('./portal/table-page').then((m) => m.TableOrderPage) },
  { path: '**', redirectTo: '' },
];
