import { Routes } from '@angular/router';
import { PosShell } from './pos-shell';

export const POS_ROUTES: Routes = [{
  path: '', component: PosShell, children: [
    { path: '', pathMatch: 'full', redirectTo: 'floor' },
    { path: 'floor', loadComponent: () => import('./floor').then((m) => m.PosFloor) },
    { path: 'orders', loadComponent: () => import('./orders-list').then((m) => m.PosOrders) },
    { path: 'catering', loadComponent: () => import('./catering').then((m) => m.PosCatering) },
    { path: 'online', loadComponent: () => import('./online-orders').then((m) => m.PosOnlineOrders) },
    { path: 'drawer', loadComponent: () => import('./drawer').then((m) => m.PosDrawer) },
    { path: 'new', loadComponent: () => import('./order-screen').then((m) => m.OrderScreen) },
    { path: 'receipt/:id', loadComponent: () => import('./receipt-page').then((m) => m.ReceiptPage) },
    { path: 'order/:id', loadComponent: () => import('./order-screen').then((m) => m.OrderScreen) },
  ],
}];
