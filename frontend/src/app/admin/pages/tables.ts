import { Component, computed, effect, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api } from '../../core/api';
import { DiningTable, FloorArea, TableShape } from '../../core/models';
import { Modal } from '../../shared/modal';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

const CELL = 44;
const GRID_W = 20;
const GRID_H = 14;

@Component({
  selector: 'app-tables',
  imports: [FormsModule, Modal],
  template: `
    <div class="d-flex align-items-center mb-3 gap-2 flex-wrap">
      <h1 class="h3 me-auto mb-0">Floor & tables <small class="text-secondary fs-6">{{ ctx.location()?.name }}</small></h1>
      <button class="btn btn-outline-secondary" (click)="editArea()"><i class="bi bi-plus-lg"></i> Area</button>
      <button class="btn btn-outline-primary" (click)="editTable()"><i class="bi bi-plus-lg"></i> Table</button>
      <button class="btn btn-primary" [disabled]="!dirty()" (click)="saveLayout()"><i class="bi bi-save me-1"></i>Save layout</button>
    </div>
    <ul class="nav nav-tabs mb-0">
      @for (a of areas(); track a.id) {
        <li class="nav-item"><a class="nav-link" role="button" [class.active]="a.id === areaId()" (click)="areaId.set(a.id)" (dblclick)="editArea(a)">{{ a.name }}</a></li>
      }
      <li class="nav-item"><a class="nav-link" role="button" [class.active]="areaId() === null" (click)="areaId.set(null)">Unassigned</a></li>
    </ul>
    <div class="floor border border-top-0 bg-body-tertiary mb-3" [style.width.px]="gridW * cell" [style.height.px]="gridH * cell"
         (pointermove)="drag($event)" (pointerup)="drop()" (pointerleave)="drop()">
      @for (t of visible(); track t.id) {
        <div class="tbl" [class.round]="t.shape === 'round'" [class.oos]="t.out_of_service"
             [style.left.px]="t.pos_x * cell" [style.top.px]="t.pos_y * cell" [style.width.px]="t.width * cell - 6" [style.height.px]="t.height * cell - 6"
             (pointerdown)="grab($event, t)" (dblclick)="editTable(t)">
          <div class="fw-bold">{{ t.label }}</div><div class="small"><i class="bi bi-person"></i> {{ t.seats }}</div>
        </div>
      }
    </div>
    <p class="small text-secondary">Drag tables to arrange them, double-click a table or area tab to edit, then save the layout.</p>

    @if (af) {
      <app-modal [title]="af.id ? 'Edit area' : 'New area'" (closed)="af = null">
        <form id="af" (ngSubmit)="saveArea()"><label class="form-label" for="an">Name</label>
          <input id="an" class="form-control" name="name" [(ngModel)]="af.name" required placeholder="e.g. Patio"></form>
        <div footer>@if (af.id) { <button class="btn btn-outline-danger me-auto" (click)="deleteArea()">Delete</button> }
          <button class="btn btn-secondary" (click)="af = null">Cancel</button><button class="btn btn-primary" form="af">Save</button></div>
      </app-modal>
    }
    @if (tf) {
      <app-modal [title]="tf.id ? 'Edit table ' + tf.label : 'New table'" (closed)="tf = null">
        <form id="tf" class="row g-3" (ngSubmit)="saveTable()">
          <div class="col-6"><label class="form-label" for="t1">Label</label><input id="t1" class="form-control" name="label" [(ngModel)]="tf.label" required maxlength="20"></div>
          <div class="col-6"><label class="form-label" for="t2">Seats</label><input id="t2" class="form-control" type="number" min="1" max="100" name="seats" [(ngModel)]="tf.seats"></div>
          <div class="col-6"><label class="form-label" for="t3">Shape</label>
            <select id="t3" class="form-select" name="shape" [(ngModel)]="tf.shape">@for (s of shapes; track s) { <option [value]="s">{{ s }}</option> }</select></div>
          <div class="col-6"><label class="form-label" for="t4">Area</label>
            <select id="t4" class="form-select" name="area" [(ngModel)]="tf.area_id"><option [ngValue]="null">Unassigned</option>
              @for (a of areas(); track a.id) { <option [ngValue]="a.id">{{ a.name }}</option> }</select></div>
          <div class="col-6"><label class="form-label" for="t5">Width (cells)</label><input id="t5" class="form-control" type="number" min="1" max="6" name="w" [(ngModel)]="tf.width"></div>
          <div class="col-6"><label class="form-label" for="t6">Height (cells)</label><input id="t6" class="form-control" type="number" min="1" max="6" name="h" [(ngModel)]="tf.height"></div>
          <div class="col-12 form-check ms-2"><input id="t7" class="form-check-input" type="checkbox" name="oos" [(ngModel)]="tf.out_of_service">
            <label class="form-check-label" for="t7">Out of service</label></div>
        </form>
        <div footer>@if (tf.id) { <button class="btn btn-outline-danger me-auto" (click)="deleteTable()">Delete</button> }
          <button class="btn btn-secondary" (click)="tf = null">Cancel</button><button class="btn btn-primary" form="tf">Save</button></div>
      </app-modal>
    }`,
  styles: `
    .floor { position: relative; overflow: auto; max-width: 100%; touch-action: none;
      background-image: linear-gradient(to right, rgba(0,0,0,.05) 1px, transparent 1px), linear-gradient(to bottom, rgba(0,0,0,.05) 1px, transparent 1px);
      background-size: 44px 44px; }
    .tbl { position: absolute; margin: 3px; background: #fff; border: 2px solid var(--bs-primary); border-radius: 8px; display: flex; flex-direction: column;
      align-items: center; justify-content: center; cursor: grab; user-select: none; box-shadow: 0 1px 3px rgba(0,0,0,.15); }
    .tbl.round { border-radius: 50%; }
    .tbl.oos { border-color: var(--bs-secondary); opacity: .6; }`,
})
export class TablesPage {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  ctx = inject(AdminContext);
  cell = CELL; gridW = GRID_W; gridH = GRID_H;
  shapes: TableShape[] = ['square', 'round', 'rectangle'];
  areas = signal<FloorArea[]>([]);
  tables = signal<DiningTable[]>([]);
  areaId = signal<string | null>(null);
  dirty = signal(false);
  visible = computed(() => this.tables().filter((t) => t.area_id === this.areaId() && t.is_active));
  private dragging: { t: DiningTable; dx: number; dy: number; host: DOMRect } | null = null;
  af: { id?: string; name: string } | null = null;
  tf: Partial<DiningTable> & { label: string } | null = null;

  constructor() { effect(() => { const id = this.ctx.location()?.id; if (id) this.load(id); }); }

  async load(locId: string, keepArea = false) {
    try {
      const [a, t] = await Promise.all([this.api.get<FloorArea[]>(`/locations/${locId}/floor-areas`), this.api.get<DiningTable[]>(`/locations/${locId}/tables`)]);
      this.areas.set(a); this.tables.set(t); this.dirty.set(false);
      if (!keepArea || !a.some((x) => x.id === this.areaId())) this.areaId.set(a[0]?.id ?? null);
    } catch (e) { this.toasts.error(e); }
  }

  grab(ev: PointerEvent, t: DiningTable) {
    const host = (ev.currentTarget as HTMLElement).parentElement!.getBoundingClientRect();
    this.dragging = { t, dx: ev.clientX - host.left - t.pos_x * CELL, dy: ev.clientY - host.top - t.pos_y * CELL, host };
  }
  drag(ev: PointerEvent) {
    const d = this.dragging; if (!d) return;
    const x = Math.max(0, Math.min(GRID_W - d.t.width, Math.round((ev.clientX - d.host.left - d.dx) / CELL)));
    const y = Math.max(0, Math.min(GRID_H - d.t.height, Math.round((ev.clientY - d.host.top - d.dy) / CELL)));
    if (x !== d.t.pos_x || y !== d.t.pos_y) {
      this.tables.update((ts) => ts.map((t) => (t.id === d.t.id ? { ...t, pos_x: x, pos_y: y } : t)));
      d.t = this.tables().find((t) => t.id === d.t.id)!;
      this.dirty.set(true);
    }
  }
  drop() { this.dragging = null; }

  async saveLayout() {
    const loc = this.ctx.location(); if (!loc) return;
    try {
      await this.api.put(`/locations/${loc.id}/tables/layout`, this.tables().map((t) => ({ id: t.id, area_id: t.area_id, pos_x: t.pos_x, pos_y: t.pos_y, width: t.width, height: t.height })));
      this.dirty.set(false); this.toasts.success('Layout saved');
    } catch (e) { this.toasts.error(e); }
  }

  editArea(a?: FloorArea) { this.af = a ? { id: a.id, name: a.name } : { name: '' }; }
  async saveArea() {
    const loc = this.ctx.location(); if (!this.af || !loc) return;
    try {
      if (this.af.id) await this.api.patch(`/floor-areas/${this.af.id}`, { name: this.af.name });
      else { const a = await this.api.post<FloorArea>(`/locations/${loc.id}/floor-areas`, { name: this.af.name, sort_order: this.areas().length }); this.areaId.set(a.id); }
      this.af = null; await this.load(loc.id, true);
    } catch (e) { this.toasts.error(e); }
  }
  async deleteArea() {
    if (!this.af?.id || !confirm('Delete this area? Its tables become unassigned.')) return;
    try { await this.api.delete(`/floor-areas/${this.af.id}`); this.af = null; await this.load(this.ctx.location()!.id); } catch (e) { this.toasts.error(e); }
  }

  editTable(t?: DiningTable) {
    if (this.dirty() && t) { this.toasts.show('Save the layout first', 'warning'); return; }
    const used = new Set(this.visible().map((x) => `${x.pos_x},${x.pos_y}`));
    let x = 0, y = 0;
    while (used.has(`${x},${y}`) && y < GRID_H) { x += 3; if (x >= GRID_W - 1) { x = 0; y += 3; } }
    this.tf = t ? { ...t } : { label: String(this.tables().length + 1), seats: 4, shape: 'square', area_id: this.areaId(), width: 2, height: 2, pos_x: x, pos_y: y, out_of_service: false };
  }
  async saveTable() {
    const loc = this.ctx.location(); const f = this.tf; if (!f || !loc) return;
    const body = { label: f.label, seats: f.seats, shape: f.shape, area_id: f.area_id ?? null, width: f.width, height: f.height, out_of_service: f.out_of_service, pos_x: f.pos_x, pos_y: f.pos_y };
    try {
      if (f.id) await this.api.patch(`/tables/${f.id}`, body); else await this.api.post(`/locations/${loc.id}/tables`, body);
      this.tf = null; await this.load(loc.id, true);
    } catch (e) { this.toasts.error(e); }
  }
  async deleteTable() {
    if (!this.tf?.id || !confirm(`Delete table ${this.tf.label}?`)) return;
    try { await this.api.delete(`/tables/${this.tf.id}`); this.tf = null; await this.load(this.ctx.location()!.id, true); } catch (e) { this.toasts.error(e); }
  }
}
