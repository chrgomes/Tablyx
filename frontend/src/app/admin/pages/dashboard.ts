import { Component, OnInit, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Api } from '../../core/api';
import { AdminSession } from '../../core/admin-session';
import { Device, DiningTable, Employee, Menu, OrderSummary, Page, TaxRate } from '../../core/models';
import { MoneyPipe } from '../../shared/money';
import { AdminContext } from '../admin-context';

interface Step { done: boolean; label: string; link: string; hint: string; }

@Component({
  selector: 'app-dashboard',
  imports: [RouterLink, MoneyPipe],
  template: `
    <h1 class="h3 mb-1">Welcome, {{ session.me()?.first_name }}</h1>
    <p class="text-secondary">{{ ctx.restaurant()?.name }} · {{ ctx.location()?.name }}</p>
    <div class="row g-3 mb-4">
      <div class="col-6 col-lg-3"><div class="card"><div class="card-body">
        <div class="text-secondary small">Open orders</div><div class="fs-3 fw-semibold">{{ openCount() }}</div></div></div></div>
      <div class="col-6 col-lg-3"><div class="card"><div class="card-body">
        <div class="text-secondary small">Orders today</div><div class="fs-3 fw-semibold">{{ todayCount() }}</div></div></div></div>
      <div class="col-6 col-lg-3"><div class="card"><div class="card-body">
        <div class="text-secondary small">Open order value</div><div class="fs-3 fw-semibold">{{ openValue() | money }}</div></div></div></div>
      <div class="col-6 col-lg-3"><div class="card"><div class="card-body">
        <div class="text-secondary small">Active terminals</div><div class="fs-3 fw-semibold">{{ deviceCount() }}</div></div></div></div>
    </div>
    @if (steps().length) {
      <div class="card">
        <div class="card-header fw-semibold">Set up {{ ctx.location()?.name }}</div>
        <ul class="list-group list-group-flush">
          @for (s of steps(); track s.label) {
            <li class="list-group-item d-flex align-items-center">
              <i class="bi fs-5 me-3" [class]="s.done ? 'bi-check-circle-fill text-success' : 'bi-circle text-secondary'"></i>
              <div class="me-auto"><div [class.text-decoration-line-through]="s.done">{{ s.label }}</div>
                <div class="small text-secondary">{{ s.hint }}</div></div>
              @if (!s.done) { <a class="btn btn-sm btn-outline-primary" [routerLink]="s.link">Open</a> }
            </li>
          }
        </ul>
      </div>
    }`,
})
export class DashboardPage implements OnInit {
  private api = inject(Api).admin;
  session = inject(AdminSession);
  ctx = inject(AdminContext);
  openCount = signal(0);
  todayCount = signal(0);
  openValue = signal(0);
  deviceCount = signal(0);
  steps = signal<Step[]>([]);

  async ngOnInit() {
    const loc = this.ctx.location();
    if (!loc) return;
    const start = new Date(); start.setHours(0, 0, 0, 0);
    const can = (p: string) => this.session.has(p);
    const [open, today, rates, menus, employees, devices, tables] = await Promise.all([
      this.api.get<Page<OrderSummary>>('/orders', { location_id: loc.id, status: ['open', 'held'], limit: 200 }),
      this.api.get<Page<OrderSummary>>('/orders', { location_id: loc.id, since: start.toISOString(), limit: 1 }),
      this.api.get<TaxRate[]>(`/locations/${loc.id}/tax-rates`),
      this.api.get<Menu[]>('/menus'),
      can('employees.manage') ? this.api.get<Employee[]>('/employees') : Promise.resolve(null),
      can('devices.manage') ? this.api.get<Device[]>('/devices', { location_id: loc.id }) : Promise.resolve(null),
      this.api.get<DiningTable[]>(`/locations/${loc.id}/tables`),
    ]);
    this.openCount.set(open.total);
    this.openValue.set(open.items.reduce((s, o) => s + o.total_cents, 0));
    this.todayCount.set(today.total);
    this.deviceCount.set(devices?.filter((d) => d.status === 'active').length ?? 0);
    const menuHere = menus.some((m) => m.is_active && m.location_ids.includes(loc.id) && m.categories.some((c) => c.product_ids.length));
    this.steps.set([
      { done: rates.length > 0 && rates.every((r) => !r.needs_review), label: 'Confirm sales tax rates', link: '/admin/locations',
        hint: 'Default provincial rates were added; review them with your accountant.' },
      { done: menuHere, label: 'Build a menu for this location', link: '/admin/menus', hint: 'Create products, put them in categories, and offer the menu here.' },
      { done: tables.length > 0, label: 'Lay out your tables', link: '/admin/tables', hint: 'Needed for dine-in service.' },
      { done: (employees?.filter((e) => e.has_pin).length ?? 0) > 1, label: 'Add staff with PINs', link: '/admin/employees', hint: 'Each person signs in to the POS with their own PIN.' },
      { done: this.deviceCount() > 0, label: 'Register a POS terminal', link: '/admin/devices', hint: 'Do this on the tablet or computer that will take orders.' },
    ]);
  }
}
