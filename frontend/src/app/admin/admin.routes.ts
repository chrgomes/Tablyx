import { Routes } from '@angular/router';
import { featureGuard } from '../core/guards';
import { AdminShell } from './admin-shell';

export const ADMIN_ROUTES: Routes = [{
  path: '', component: AdminShell, children: [
    { path: '', loadComponent: () => import('./pages/dashboard').then((m) => m.DashboardPage) },
    { path: 'reports', loadComponent: () => import('./pages/reports').then((m) => m.ReportsPage) },
    { path: 'alerts', canActivate: [featureGuard('advanced_analytics')], loadComponent: () => import('./pages/alerts').then((m) => m.AlertsPage) },
    { path: 'insights', canActivate: [featureGuard('advanced_analytics')], loadComponent: () => import('./pages/insights').then((m) => m.InsightsPage) },
    { path: 'analytics-settings', loadComponent: () => import('./pages/analytics-settings').then((m) => m.AnalyticsSettingsPage) },
    { path: 'business', loadComponent: () => import('./pages/business').then((m) => m.BusinessPage) },
    { path: 'locations', loadComponent: () => import('./pages/locations').then((m) => m.LocationsPage) },
    { path: 'employees', loadComponent: () => import('./pages/employees').then((m) => m.EmployeesPage) },
    { path: 'roles', loadComponent: () => import('./pages/roles').then((m) => m.RolesPage) },
    { path: 'devices', loadComponent: () => import('./pages/devices').then((m) => m.DevicesPage) },
    { path: 'menus', loadComponent: () => import('./pages/menus').then((m) => m.MenusPage) },
    { path: 'products', loadComponent: () => import('./pages/products').then((m) => m.ProductsPage) },
    { path: 'modifiers', loadComponent: () => import('./pages/modifiers').then((m) => m.ModifiersPage) },
    { path: 'tables', loadComponent: () => import('./pages/tables').then((m) => m.TablesPage) },
    { path: 'orders', loadComponent: () => import('./pages/orders').then((m) => m.OrdersPage) },
    { path: 'payments', loadComponent: () => import('./pages/payments').then((m) => m.PaymentsPage) },
    { path: 'transactions', loadComponent: () => import('./pages/transactions').then((m) => m.TransactionsPage) },
    { path: 'catering', loadComponent: () => import('./pages/catering').then((m) => m.CateringPage) },
    { path: 'catering/setup', loadComponent: () => import('./pages/catering-setup').then((m) => m.CateringSetupPage) },
    { path: 'catering/production', loadComponent: () => import('./pages/catering-production').then((m) => m.CateringProductionPage) },
    { path: 'catering/:id', loadComponent: () => import('./pages/catering-event').then((m) => m.CateringEventPage) },
    { path: 'online', loadComponent: () => import('./pages/online').then((m) => m.OnlinePage) },
    { path: 'kitchen', loadComponent: () => import('./pages/kitchen').then((m) => m.KitchenPage) },
    { path: 'kitchen-performance', loadComponent: () => import('./pages/kitchen-performance').then((m) => m.KitchenPerformancePage) },
    { path: 'inventory', loadComponent: () => import('./pages/inventory').then((m) => m.InventoryPage) },
    { path: 'customers', loadComponent: () => import('./pages/customers').then((m) => m.CustomersPage) },
    { path: 'staff', loadComponent: () => import('./pages/staff').then((m) => m.StaffPage) },
    { path: 'plan', loadComponent: () => import('./pages/plan').then((m) => m.PlanPage) },
    { path: 'billing', loadComponent: () => import('./pages/billing').then((m) => m.BillingPage) },
    { path: 'support-access', loadComponent: () => import('./pages/support-access').then((m) => m.SupportAccessPage) },
    { path: 'audit', loadComponent: () => import('./pages/audit').then((m) => m.AuditPage) },
  ],
}];
