import { Component, computed, effect, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { Api } from '../../core/api';
import { Menu, TruckStop } from '../../core/models';
import { isoToZoned, zonedText, zonedToIso } from '../../core/zoned';
import { Modal } from '../../shared/modal';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

interface StopForm { id: string | null; place_name: string; address: string; notes: string; date: string; start: string; end: string;
  menu_id: string | null; started: boolean; }

/** A food truck's schedule (quick service part 2): where it will be, when, and with which menu. */
@Component({
  selector: 'app-stops',
  imports: [FormsModule, Modal, RouterLink],
  template: `
    <div class="d-flex align-items-center mb-3 gap-2 flex-wrap">
      <h1 class="h3 me-auto mb-0">Stops <small class="text-secondary fs-6">{{ loc()?.name }}</small></h1>
      @if (ctx.locations().length > 1) {
        <select class="form-select w-auto" [ngModel]="ctx.location()?.id" (ngModelChange)="ctx.selectLocation($event)" aria-label="Location">
          @for (l of ctx.locations(); track l.id) { <option [value]="l.id">{{ l.name }}</option> }</select>
      }
      @if (loc()?.truck_stops) { <button class="btn btn-primary" (click)="edit()" data-test="add-stop"><i class="bi bi-plus-lg me-1"></i>Add stop</button> }
    </div>
    @if (loc() && !loc()!.truck_stops) {
      <div class="alert alert-info">Truck stops are off for {{ loc()!.name }}. Turn on <strong>Truck stops</strong> in
        <a routerLink="/admin/locations">Locations</a> to plan where the truck sells.</div>
    } @else {
      <p class="text-secondary small">Online ordering is open only during a stop, and pickup orders are collected at the stop's address.
        Times are in the truck's time zone ({{ tz() }}). Staff can also start a stop from the POS when they park.</p>
      @if (current(); as c) {
        <div class="card border-success mb-3" data-test="current-stop"><div class="card-body d-flex align-items-center gap-3 flex-wrap">
          <span class="badge text-bg-success">Now</span>
          <div class="me-auto"><div class="fw-semibold">{{ c.place_name }}</div>
            <div class="small text-secondary">{{ c.address }} · until {{ time(c.ends_at) }}@if (c.menu_name) { · {{ c.menu_name }} menu } · {{ c.orders }} order{{ c.orders === 1 ? '' : 's' }}</div></div>
          <button class="btn btn-outline-secondary btn-sm" (click)="edit(c)">Change</button>
          <button class="btn btn-outline-danger btn-sm" (click)="end(c)" data-test="end-stop">End now</button>
        </div></div>
      }
      <h2 class="h6 mt-3">Coming up</h2>
      <div class="table-responsive"><table class="table align-middle" data-test="upcoming">
        <thead><tr><th>When</th><th>Place</th><th>Menu</th><th>Orders</th><th></th></tr></thead>
        <tbody>
          @for (s of upcoming(); track s.id) {
            <tr><td class="text-nowrap">{{ day(s.starts_at) }}<br><span class="small text-secondary">{{ time(s.starts_at) }}–{{ time(s.ends_at) }}</span></td>
              <td><div class="fw-semibold">{{ s.place_name }}</div><div class="small text-secondary">{{ s.address }}@if (s.notes) { · {{ s.notes }} }</div></td>
              <td>{{ s.menu_name ?? 'Usual menu' }}</td><td>{{ s.orders }}</td>
              <td class="text-end text-nowrap"><button class="btn btn-sm btn-outline-secondary me-1" (click)="edit(s)" aria-label="Edit"><i class="bi bi-pencil"></i></button>
                <button class="btn btn-sm btn-outline-secondary me-1" (click)="copy(s)" title="Same place, another day" aria-label="Copy"><i class="bi bi-copy"></i></button>
                <button class="btn btn-sm btn-outline-danger" (click)="remove(s)" aria-label="Delete"><i class="bi bi-trash"></i></button></td></tr>
          } @empty { <tr><td colspan="5" class="text-secondary text-center py-3">No stops planned. Add where the truck will be.</td></tr> }
        </tbody></table></div>
      @if (past().length) {
        <h2 class="h6 mt-3">Last two weeks</h2>
        <div class="table-responsive"><table class="table table-sm align-middle text-secondary">
          <tbody>@for (s of past(); track s.id) {
            <tr><td class="text-nowrap">{{ day(s.starts_at) }} {{ time(s.starts_at) }}–{{ time(s.ends_at) }}</td><td>{{ s.place_name }}</td><td>{{ s.orders }} orders</td>
              <td class="text-end"><button class="btn btn-sm btn-link" (click)="copy(s)">Go again</button></td></tr>
          }</tbody></table></div>
        <p class="small text-secondary">Sales by stop are in <a routerLink="/admin/reports">Reports</a>.</p>
      }
    }

    @if (f) {
      <app-modal [title]="f.id ? 'Change stop' : 'New stop'" (closed)="f = null">
        <form id="sf" class="row g-3" (ngSubmit)="save()">
          <div class="col-12"><label class="form-label" for="s1">Place</label>
            <input id="s1" class="form-control" name="place" [(ngModel)]="f.place_name" required maxlength="120" placeholder="e.g. Ontario Place" data-test="stop-place"></div>
          <div class="col-12"><label class="form-label" for="s2">Address for pickups</label>
            <input id="s2" class="form-control" name="addr" [(ngModel)]="f.address" maxlength="250" placeholder="955 Lake Shore Blvd W, Toronto" data-test="stop-address"></div>
          <div class="col-12"><label class="form-label" for="s3">Note for customers (optional)</label>
            <input id="s3" class="form-control" name="notes" [(ngModel)]="f.notes" maxlength="300" placeholder="By the east gate"></div>
          <div class="col-sm-5"><label class="form-label" for="s4">Date</label>
            <input id="s4" class="form-control" type="date" name="date" [(ngModel)]="f.date" required [disabled]="f.started" data-test="stop-date"></div>
          <div class="col-6 col-sm-3"><label class="form-label" for="s5">From</label>
            <input id="s5" class="form-control" type="time" name="start" [(ngModel)]="f.start" required [disabled]="f.started" data-test="stop-start"></div>
          <div class="col-6 col-sm-4"><label class="form-label" for="s6">Until</label>
            <input id="s6" class="form-control" type="time" name="end" [(ngModel)]="f.end" required data-test="stop-end"></div>
          <div class="col-12"><label class="form-label" for="s7">Menu</label>
            <select id="s7" class="form-select" name="menu" [(ngModel)]="f.menu_id" data-test="stop-menu"><option [ngValue]="null">The usual menu</option>
              @for (m of menus(); track m.id) { <option [ngValue]="m.id">{{ m.name }}</option> }</select>
            <div class="form-text">An event menu (festival prices, a short menu) replaces the usual one during this stop, on the POS and online.</div></div>
        </form>
        <div footer><button class="btn btn-secondary" (click)="f = null">Cancel</button><button class="btn btn-primary" form="sf" data-test="stop-save">Save</button></div>
      </app-modal>
    }`,
})
export class StopsPage {
  ctx = inject(AdminContext);
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  loc = this.ctx.location;
  stops = signal<TruckStop[]>([]);
  menus = signal<Menu[]>([]);
  f: StopForm | null = null;
  tz = computed(() => this.loc()?.timezone ?? 'America/Toronto');
  current = computed(() => this.stops().find((s) => s.status === 'current') ?? null);
  upcoming = computed(() => this.stops().filter((s) => s.status === 'upcoming'));
  past = computed(() => this.stops().filter((s) => s.status === 'ended').reverse());

  constructor() {
    effect(() => { const l = this.loc(); if (l?.truck_stops) this.load(l.id); });
  }

  async load(id = this.loc()!.id) {
    try {
      const [stops, menus] = await Promise.all([this.api.get<TruckStop[]>(`/locations/${id}/stops`),
        this.api.get<Menu[]>('/menus', { restaurant_id: this.loc()!.restaurant_id })]);
      this.stops.set(stops);
      this.menus.set(menus.filter((m) => m.is_active));
    } catch (e) { this.toasts.error(e); }
  }

  day(iso: string) { return zonedText(iso, this.tz(), { weekday: 'short', month: 'short', day: 'numeric' }); }
  time(iso: string) { return zonedText(iso, this.tz(), { hour: 'numeric', minute: '2-digit' }); }

  edit(s?: TruckStop) {
    if (!s) {
      const today = isoToZoned(new Date().toISOString(), this.tz()).date;
      this.f = { id: null, place_name: '', address: '', notes: '', date: today, start: '11:00', end: '15:00', menu_id: null, started: false };
      return;
    }
    const a = isoToZoned(s.starts_at, this.tz()), b = isoToZoned(s.ends_at, this.tz());
    this.f = { id: s.id, place_name: s.place_name, address: s.address ?? '', notes: s.notes ?? '', date: a.date, start: a.time, end: b.time,
      menu_id: s.menu_id, started: s.status === 'current' };
  }

  copy(s: TruckStop) {
    this.edit(s);
    const tomorrow = isoToZoned(new Date(Date.now() + 86400000).toISOString(), this.tz()).date;
    this.f = { ...this.f!, id: null, date: tomorrow, started: false };
  }

  async save() {
    const f = this.f!;
    const startIso = f.started ? this.current()!.starts_at : zonedToIso(f.date, f.start, this.tz());
    const startDay = f.started ? isoToZoned(startIso, this.tz()).date : f.date;
    let endIso = zonedToIso(startDay, f.end, this.tz());
    if (new Date(endIso) <= new Date(startIso)) endIso = zonedToIso(nextDay(startDay), f.end, this.tz());  // runs past midnight
    const body: Record<string, unknown> = { place_name: f.place_name, address: f.address || null, notes: f.notes || null,
      ends_at: endIso, menu_id: f.menu_id };
    if (!f.started) body['starts_at'] = startIso;
    try {
      if (f.id) await this.api.patch(`/stops/${f.id}`, body);
      else await this.api.post(`/locations/${this.loc()!.id}/stops`, body);
      this.f = null;
      this.toasts.success('Stop saved');
      await this.load();
    } catch (e) { this.toasts.error(e); }
  }

  async end(s: TruckStop) {
    if (!confirm(`End the stop at ${s.place_name} now? Online ordering closes until the next stop.`)) return;
    try { await this.api.post(`/stops/${s.id}/end`); await this.load(); } catch (e) { this.toasts.error(e); }
  }

  async remove(s: TruckStop) {
    if (!confirm(`Delete the stop at ${s.place_name}?`)) return;
    try { await this.api.delete(`/stops/${s.id}`); await this.load(); } catch (e) { this.toasts.error(e); }
  }
}

function nextDay(date: string): string {
  const [y, m, d] = date.split('-').map(Number);
  return new Date(Date.UTC(y, m - 1, d + 1)).toISOString().slice(0, 10);
}
