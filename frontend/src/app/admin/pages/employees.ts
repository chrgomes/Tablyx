import { Component, OnInit, computed, inject, signal } from '@angular/core';
import { SlicePipe } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { Api } from '../../core/api';
import { AdminSession } from '../../core/admin-session';
import { Employee } from '../../core/models';
import { Modal } from '../../shared/modal';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

interface EmpForm {
  id?: string; first_name: string; last_name: string; display_name: string; email: string; phone: string;
  password: string; pin: string; role_id: string; location_ids: string[]; is_active: boolean; has_pin?: boolean; rate: number | null; hired_on: string; ended_on: string;
}

@Component({
  selector: 'app-employees',
  imports: [FormsModule, Modal, SlicePipe],
  template: `
    <div class="d-flex align-items-center mb-3 gap-2 flex-wrap">
      <h1 class="h3 me-auto mb-0">Employees</h1>
      <div class="form-check form-switch"><input id="inact" class="form-check-input" type="checkbox" [checked]="showInactive()" (change)="showInactive.set(!showInactive()); load()">
        <label class="form-check-label" for="inact">Show inactive</label></div>
      <button class="btn btn-primary" (click)="edit()"><i class="bi bi-person-plus me-1"></i>Add employee</button>
    </div>
    <div class="card"><div class="table-responsive">
      <table class="table table-hover mb-0 align-middle">
        <thead><tr><th>Name</th><th>Role</th><th>Locations</th><th>Sign-in</th><th>Last sign-in</th></tr></thead>
        <tbody>
          @for (e of employees(); track e.id) {
            <tr role="button" (click)="edit(e)" [class.text-secondary]="!e.is_active">
              <td class="fw-semibold">{{ e.first_name }} {{ e.last_name }} @if (!e.is_active) { <span class="badge text-bg-secondary">Inactive</span> }</td>
              <td>{{ ctx.roleName(e.role_id) }}</td>
              <td class="small">{{ locNames(e) }}</td>
              <td>@if (e.has_pin) { <span class="badge text-bg-light"><i class="bi bi-123"></i> PIN</span> }
                  @if (e.has_password) { <span class="badge text-bg-light ms-1"><i class="bi bi-envelope"></i> Email</span> }</td>
              <td class="small text-secondary">{{ e.last_login_at ? (e.last_login_at | slice:0:16).replace('T', ' ') : '—' }}</td>
            </tr>
          } @empty { <tr><td colspan="5" class="text-center text-secondary py-4">No employees</td></tr> }
        </tbody>
      </table>
    </div></div>

    @if (form) {
      <app-modal [title]="form.id ? 'Edit employee' : 'Add employee'" size="lg" (closed)="form = null">
        <form id="ef" class="row g-3" (ngSubmit)="save()">
          <div class="col-md-4"><label class="form-label" for="ef1">First name</label><input id="ef1" class="form-control" name="fn" [(ngModel)]="form.first_name" required></div>
          <div class="col-md-4"><label class="form-label" for="ef2">Last name</label><input id="ef2" class="form-control" name="ln" [(ngModel)]="form.last_name"></div>
          <div class="col-md-4"><label class="form-label" for="ef3">Display name</label><input id="ef3" class="form-control" name="dn" [(ngModel)]="form.display_name" placeholder="On tickets"></div>
          <div class="col-md-6"><label class="form-label" for="ef4">Role</label>
            <select id="ef4" class="form-select" name="role" [(ngModel)]="form.role_id" (ngModelChange)="roleId.set($event)" required>
              @for (r of ctx.roles(); track r.id) { <option [value]="r.id">{{ r.name }}</option> }</select></div>
          <div class="col-md-6"><label class="form-label" for="ef5">Phone</label><input id="ef5" class="form-control" name="ph" [(ngModel)]="form.phone"></div>
          <div class="col-md-3"><label class="form-label" for="efh">Start date</label>
            <input id="efh" class="form-control" type="date" name="hired" [(ngModel)]="form.hired_on"></div>
          <div class="col-md-3"><label class="form-label" for="efe">End date</label>
            <input id="efe" class="form-control" type="date" name="ended" [(ngModel)]="form.ended_on" [min]="form.hired_on">
            <div class="form-text">Set when deactivated; used for staff turnover.</div></div>
          @if (canPay) {
            <div class="col-md-6"><label class="form-label" for="efr">Hourly rate ($)</label>
              <input id="efr" class="form-control" type="number" min="0" step="0.01" name="rate" [(ngModel)]="form.rate">
              <div class="form-text">Used for labour cost in reports. Visible only to roles with labour analytics.</div></div>
          }
          <div class="col-12"><span class="form-label d-block">Locations</span>
            @if (selectedRole()?.all_locations) { <div class="small text-secondary">This role has access to all locations.</div> }
            @else {
              @for (l of ctx.locations(); track l.id) {
                <div class="form-check form-check-inline"><input class="form-check-input" type="checkbox" [id]="'el' + l.id" [checked]="form.location_ids.includes(l.id)" (change)="toggleLoc(l.id)">
                  <label class="form-check-label" [for]="'el' + l.id">{{ l.name }}</label></div>
              }
            }</div>
          <div class="col-md-6"><label class="form-label" for="ef6">POS PIN</label>
            <input id="ef6" class="form-control" name="pin" [(ngModel)]="form.pin" inputmode="numeric" pattern="\\d{4,8}" autocomplete="off"
                   [placeholder]="form.has_pin ? 'Leave blank to keep current PIN' : '4–8 digits'">
            <div class="form-text">Unique per person; used to sign in on terminals and approve actions.</div></div>
          <div class="col-md-6"></div>
          <div class="col-md-6"><label class="form-label" for="ef7">Email (back-office sign-in)</label>
            <input id="ef7" class="form-control" type="email" name="em" [(ngModel)]="form.email" autocomplete="off"></div>
          <div class="col-md-6"><label class="form-label" for="ef8">Password</label>
            <input id="ef8" class="form-control" type="password" name="pw" [(ngModel)]="form.password" minlength="10" autocomplete="new-password"
                   [placeholder]="form.id ? 'Leave blank to keep' : 'Optional, min 10 characters'"></div>
          @if (form.id) { <div class="col-12 form-check ms-2"><input id="ef9" class="form-check-input" type="checkbox" name="act" [(ngModel)]="form.is_active">
            <label class="form-check-label" for="ef9">Active</label></div> }
        </form>
        <div footer>
          @if (form.id && form.has_pin) { <button class="btn btn-outline-secondary me-auto" (click)="clearPin()">Remove PIN</button> }
          <button class="btn btn-secondary" (click)="form = null">Cancel</button><button class="btn btn-primary" form="ef" [disabled]="busy()">Save</button></div>
      </app-modal>
    }`,
})
export class EmployeesPage implements OnInit {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  ctx = inject(AdminContext);
  session = inject(AdminSession);
  employees = signal<Employee[]>([]);
  showInactive = signal(false);
  busy = signal(false);
  form: EmpForm | null = null;
  canPay = inject(AdminSession).has('analytics.labour');
  roleId = signal('');
  selectedRole = computed(() => this.ctx.roles().find((r) => r.id === this.roleId()));

  ngOnInit() { this.load(); }

  async load() {
    try { this.employees.set(await this.api.get<Employee[]>('/employees', { include_inactive: this.showInactive() })); }
    catch (e) { this.toasts.error(e); }
  }

  locNames(e: Employee) {
    if (this.ctx.roles().find((r) => r.id === e.role_id)?.all_locations) return 'All locations';
    return e.location_ids.map((id) => this.ctx.locationName(id)).join(', ') || '—';
  }

  edit(e?: Employee) {
    const serverRole = this.ctx.roles().find((r) => r.name === 'Server')?.id ?? this.ctx.roles()[0]?.id ?? '';
    this.form = e
      ? { id: e.id, first_name: e.first_name, last_name: e.last_name, display_name: e.display_name ?? '', email: e.email ?? '',
          phone: e.phone ?? '', password: '', pin: '', role_id: e.role_id, location_ids: [...e.location_ids], is_active: e.is_active, has_pin: e.has_pin,
          rate: e.hourly_rate_cents === null || e.hourly_rate_cents === undefined ? null : e.hourly_rate_cents / 100,
          hired_on: e.hired_on ?? '', ended_on: e.ended_on ?? '' }
      : { first_name: '', last_name: '', display_name: '', email: '', phone: '', password: '', pin: '', role_id: serverRole,
          location_ids: this.ctx.location() ? [this.ctx.location()!.id] : [], is_active: true, rate: null,
          hired_on: new Date().toLocaleDateString('en-CA'), ended_on: '' };
    this.roleId.set(this.form.role_id);
  }

  toggleLoc(id: string) {
    if (!this.form) return;
    const ids = this.form.location_ids;
    this.form.location_ids = ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id];
  }

  async save() {
    const f = this.form;
    if (!f) return;
    this.busy.set(true);
    const nul = (v: string) => (v.trim() === '' ? null : v.trim());
    const body: Record<string, unknown> = {
      first_name: f.first_name, last_name: f.last_name, display_name: nul(f.display_name), email: nul(f.email), phone: nul(f.phone),
      hired_on: f.hired_on || null, ended_on: f.is_active ? null : (f.ended_on || null),
      role_id: f.role_id, location_ids: this.selectedRole()?.all_locations ? [] : f.location_ids,
    };
    if (f.password) body['password'] = f.password;
    if (this.canPay) body['hourly_rate_cents'] = f.rate === null || `${f.rate}` === '' ? null : Math.round(Number(f.rate) * 100);
    try {
      if (f.id) {
        await this.api.patch(`/employees/${f.id}`, { ...body, is_active: f.is_active });
        if (f.pin) await this.api.put(`/employees/${f.id}/pin`, { pin: f.pin });
      } else {
        await this.api.post('/employees', { ...body, pin: f.pin || null });
      }
      this.form = null;
      this.toasts.success('Employee saved');
      await Promise.all([this.load(), this.ctx.load(true)]);
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }

  async clearPin() {
    if (!this.form?.id || !confirm('Remove this PIN? The employee will not be able to sign in to terminals.')) return;
    try { await this.api.delete(`/employees/${this.form.id}/pin`); this.form = null; await this.load(); } catch (e) { this.toasts.error(e); }
  }
}
