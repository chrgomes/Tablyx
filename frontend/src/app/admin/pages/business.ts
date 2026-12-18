import { Component, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api } from '../../core/api';
import { AdminSession } from '../../core/admin-session';
import { Restaurant, Tenant } from '../../core/models';
import { Modal } from '../../shared/modal';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

@Component({
  selector: 'app-business',
  imports: [FormsModule, Modal],
  template: `
    <h1 class="h3 mb-3">Business</h1>
    @if (tenant(); as t) {
      <div class="card mb-4"><div class="card-body">
        <form class="row g-3 align-items-end" (ngSubmit)="saveTenant()">
          <div class="col-md-6"><label class="form-label" for="tn">Company name</label>
            <input id="tn" class="form-control" name="name" [(ngModel)]="tenantName" [disabled]="!canEdit" required></div>
          <div class="col-md-3"><span class="form-label d-block">Plan</span>
            <span class="badge text-bg-info text-uppercase">{{ t.plan_code }}</span> <span class="badge text-bg-secondary">{{ t.status }}</span></div>
          <div class="col-md-3 text-end">@if (canEdit) { <button class="btn btn-primary">Save</button> }</div>
        </form>
      </div></div>
    }
    <div class="d-flex align-items-center mb-2">
      <h2 class="h5 me-auto mb-0">Restaurants</h2>
      @if (canEdit) { <button class="btn btn-primary btn-sm" (click)="edit()"><i class="bi bi-plus-lg me-1"></i>Add restaurant</button> }
    </div>
    <div class="list-group">
      @for (r of ctx.restaurants(); track r.id) {
        <button class="list-group-item list-group-item-action d-flex" (click)="edit(r)" [disabled]="!canEdit">
          <div class="me-auto text-start"><div class="fw-semibold">{{ r.name }}</div>
            <div class="small text-secondary">{{ r.legal_name }} @if (r.gst_hst_number) { · GST/HST {{ r.gst_hst_number }} }</div></div>
          @if (!r.is_active) { <span class="badge text-bg-secondary align-self-center">Inactive</span> }
        </button>
      }
    </div>
    @if (form) {
      <app-modal [title]="form.id ? 'Edit restaurant' : 'Add restaurant'" (closed)="form = null">
        <form id="rf" class="row g-3" (ngSubmit)="saveRestaurant()">
          <div class="col-12"><label class="form-label" for="rn">Name</label><input id="rn" class="form-control" name="name" [(ngModel)]="form.name" required></div>
          <div class="col-12"><label class="form-label" for="rl">Legal name</label><input id="rl" class="form-control" name="legal_name" [(ngModel)]="form.legal_name"></div>
          <div class="col-md-6"><label class="form-label" for="rg">GST/HST registration no.</label>
            <input id="rg" class="form-control" name="gst" [(ngModel)]="form.gst_hst_number" placeholder="123456789 RT0001"></div>
          <div class="col-md-6"><label class="form-label" for="rq">QST registration no. (Quebec)</label>
            <input id="rq" class="form-control" name="qst" [(ngModel)]="form.qst_number"></div>
          <div class="col-md-6"><label class="form-label" for="rp">Phone</label><input id="rp" class="form-control" name="phone" [(ngModel)]="form.phone"></div>
          <div class="col-md-6"><label class="form-label" for="re">Email</label><input id="re" class="form-control" type="email" name="email" [(ngModel)]="form.email"></div>
          <div class="col-12"><label class="form-label" for="rw">Website</label><input id="rw" class="form-control" name="website" [(ngModel)]="form.website"></div>
          <div class="col-12 form-check ms-2"><input id="ra" class="form-check-input" type="checkbox" name="active" [(ngModel)]="form.is_active">
            <label class="form-check-label" for="ra">Active</label></div>
        </form>
        <div footer><button class="btn btn-secondary" (click)="form = null">Cancel</button>
          <button class="btn btn-primary" form="rf">Save</button></div>
      </app-modal>
    }`,
})
export class BusinessPage implements OnInit {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  ctx = inject(AdminContext);
  canEdit = inject(AdminSession).has('tenant.manage');
  tenant = signal<Tenant | null>(null);
  tenantName = '';
  form: (Partial<Restaurant> & { name: string }) | null = null;

  async ngOnInit() {
    const t = await this.api.get<Tenant>('/tenant');
    this.tenant.set(t);
    this.tenantName = t.name;
  }

  async saveTenant() {
    try { this.tenant.set(await this.api.patch<Tenant>('/tenant', { name: this.tenantName })); this.toasts.success('Saved'); }
    catch (e) { this.toasts.error(e); }
  }

  edit(r?: Restaurant) { this.form = r ? { ...r } : { name: '', is_active: true }; }

  async saveRestaurant() {
    if (!this.form) return;
    const { id, ...body } = this.form as Restaurant;
    const clean = Object.fromEntries(Object.entries(body).filter(([k]) => !['created_at', 'updated_at'].includes(k))
      .map(([k, v]) => [k, v === '' ? null : v]));
    try {
      if (id) await this.api.patch(`/restaurants/${id}`, clean); else await this.api.post('/restaurants', clean);
      await this.ctx.load(true);
      this.form = null;
      this.toasts.success('Restaurant saved');
    } catch (e) { this.toasts.error(e); }
  }
}
