import { DatePipe } from '@angular/common';
import { Component, effect, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { Api } from '../../core/api';
import { Production, dietaryText, stageBadge } from '../../core/catering';
import { MoneyPipe } from '../../shared/money';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

/** The day's catering: each event (time, delivery, dietary needs) and the prep list added up by station. Printable. */
@Component({
  selector: 'app-catering-production',
  imports: [FormsModule, RouterLink, DatePipe, MoneyPipe],
  styles: `@media print { :host ::ng-deep .no-print { display: none !important; } .card { break-inside: avoid; } }`,
  template: `
    <div class="d-flex align-items-center mb-3 gap-2 flex-wrap no-print">
      <a class="btn btn-link px-0 me-2" routerLink="/admin/catering"><i class="bi bi-arrow-left"></i> Catering</a>
      <h1 class="h3 me-auto mb-0">Production schedule</h1>
      <button class="btn btn-outline-secondary" (click)="shift(-1)" aria-label="Previous day"><i class="bi bi-chevron-left"></i></button>
      <input class="form-control w-auto" type="date" [(ngModel)]="day" (change)="load()" aria-label="Day" data-test="prod-day">
      <button class="btn btn-outline-secondary" (click)="shift(1)" aria-label="Next day"><i class="bi bi-chevron-right"></i></button>
      <button class="btn btn-outline-primary" (click)="print()"><i class="bi bi-printer me-1"></i>Print</button>
    </div>
    <h2 class="h5 d-none d-print-block">{{ ctx.location()?.name }} · catering {{ day }}</h2>
    @if (data(); as p) {
      @if (!p.events.length) { <div class="text-secondary text-center p-5">No accepted or confirmed catering on this day.</div> }
      @else {
        <div class="row g-3">
          <div class="col-lg-5">
            <div class="card"><div class="card-header"><strong>Prep list</strong> <span class="small text-secondary ms-1">all events, by station</span></div>
              <table class="table table-sm mb-0" data-test="prep">
                <thead><tr><th>Station</th><th>Item</th><th class="text-end">Qty</th><th class="text-end">Orders</th></tr></thead>
                <tbody>@for (r of p.prep; track $index) {
                  <tr><td class="text-secondary small">{{ r.station ?? '—' }}</td><td>{{ r.name }}</td><td class="text-end fw-bold">{{ r.quantity }}</td>
                    <td class="text-end small">{{ r.events.map(hash).join(' ') }}</td></tr> }</tbody>
              </table></div>
          </div>
          <div class="col-lg-7">
            @for (e of p.events; track e.id) {
              <div class="card mb-3"><div class="card-header d-flex align-items-center gap-2">
                <strong>#{{ e.order_number }}</strong>
                <span class="me-auto">{{ e.event_name || e.contact_name }} @if (e.company) { · {{ e.company }} }</span>
                <span class="badge" [class]="badge(e.stage).cls">{{ badge(e.stage).label }}</span></div>
                <div class="card-body small">
                  <div class="row">
                    <div class="col-sm-6">
                      <div><i class="bi" [class]="e.fulfillment === 'delivery' ? 'bi-truck' : 'bi-bag'"></i>
                        <strong>{{ e.fulfillment === 'delivery' ? 'Deliver by' : 'Pickup' }} {{ e.serve_at | date: 'h:mm a' }}</strong> · {{ e.guest_count }} guests</div>
                      @if (e.ready_at) { <div>Ready by {{ e.ready_at | date: 'h:mm a' }} @if (e.fire_at) { · to kitchen {{ e.fire_at | date: 'h:mm a' }} }</div> }
                      @if (e.address; as a) { <div class="text-secondary">{{ a.line1 }}@if (a.line2) {, {{ a.line2 }}}, {{ a.city }} @if (a.instructions) { · {{ a.instructions }} }</div> }
                      @if (e.balance_cents > 0) { <div class="text-danger">Balance to collect: {{ e.balance_cents | money }}</div> }
                    </div>
                    <div class="col-sm-6">
                      @if (dietary(e.dietary)) { <div class="fw-semibold"><i class="bi bi-exclamation-triangle text-warning me-1"></i>{{ dietary(e.dietary) }}</div> }
                      @if (e.dietary.notes) { <div>{{ e.dietary.notes }}</div> }
                      @if (e.event_instructions) { <div class="text-secondary">{{ e.event_instructions }}</div> }
                    </div>
                  </div>
                  <ul class="mb-0 mt-2">@for (l of e.lines; track l.id) {
                    <li>{{ l.quantity }} × {{ l.name }} @if (l.variant_name) { ({{ l.variant_name }}) } @if (l.notes) { — <em>{{ l.notes }}</em> }
                      @if (l.components.length) { <div class="text-secondary">{{ comps(l.components) }}</div> }</li> }</ul>
                </div></div>
            }
          </div>
        </div>
      }
    }`,
})
export class CateringProductionPage {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  ctx = inject(AdminContext);
  data = signal<Production | null>(null);
  day = new Date().toLocaleDateString('en-CA');
  badge = stageBadge;
  dietary = dietaryText;
  hash = (n: number) => '#' + n;
  comps = (c: { name: string; quantity: number }[]) => c.map((x) => `${x.quantity} × ${x.name}`).join(', ');

  constructor() { effect(() => { if (this.ctx.location()) this.load(); }); }
  shift(days: number) {
    const d = new Date(this.day + 'T12:00:00'); d.setDate(d.getDate() + days);
    this.day = d.toLocaleDateString('en-CA'); this.load();
  }
  print() { window.print(); }
  async load() {
    const loc = this.ctx.location(); if (!loc || !this.day) return;
    try { this.data.set(await this.api.get<Production>('/catering/production', { location_id: loc.id, date: this.day })); }
    catch (e) { this.toasts.error(e); }
  }
}
