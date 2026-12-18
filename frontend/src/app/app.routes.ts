import { Routes } from '@angular/router';
import { adminGuard, guestGuard } from './core/guards';

/** One PWA, separate experiences: each area is a lazily-loaded shell sharing core + shared code.
 *  Later phases add /kds (kitchen), /order/:slug (customer portal) and /platform (super-admin). */
export const routes: Routes = [
  { path: '', pathMatch: 'full', loadComponent: () => import('./home').then((m) => m.Home) },
  { path: 'admin/login', canActivate: [guestGuard], loadComponent: () => import('./auth/login').then((m) => m.LoginPage) },
  { path: 'admin/register', canActivate: [guestGuard], loadComponent: () => import('./auth/register').then((m) => m.RegisterPage) },
  { path: 'admin', canActivate: [adminGuard], loadChildren: () => import('./admin/admin.routes').then((m) => m.ADMIN_ROUTES) },
  { path: 'pos', loadChildren: () => import('./pos/pos.routes').then((m) => m.POS_ROUTES) },
  { path: '**', redirectTo: '' },
];
