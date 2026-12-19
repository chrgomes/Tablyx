import { Component, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api } from '../../core/api';
import { Department, Permission, Role, RoleTemplate } from '../../core/models';
import { Modal } from '../../shared/modal';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

@Component({
  selector: 'app-roles',
  imports: [FormsModule, Modal],
  template: `
    <div class="d-flex align-items-center mb-3">
      <h1 class="h3 me-auto mb-0">Roles & permissions</h1>
      <button class="btn btn-primary" (click)="edit()"><i class="bi bi-plus-lg me-1"></i>Add role</button>
    </div>
    <div class="row g-3">
      @for (r of ctx.roles(); track r.id) {
        <div class="col-md-6 col-xl-4">
          <div class="card h-100">
            <div class="card-body">
              <div class="d-flex mb-2"><h2 class="h5 me-auto">{{ r.name }}</h2>
                @if (r.is_system) { <span class="badge text-bg-light align-self-start">System</span> }</div>
              <div class="small text-secondary mb-2">{{ r.employee_count }} employee(s) · {{ r.all_locations ? 'All locations' : 'Assigned locations' }}
                @if (r.department) { · {{ departments[r.department] }} }</div>
              <div class="d-flex flex-wrap gap-1">@for (p of r.permissions; track p) { <span class="badge text-bg-secondary fw-normal">{{ p }}</span> }</div>
            </div>
            @if (r.name !== 'Owner' || !r.is_system) {
              <div class="card-footer bg-transparent"><button class="btn btn-sm btn-outline-secondary" (click)="edit(r)">Edit</button></div>
            }
          </div>
        </div>
      }
    </div>
    @if (form) {
      <app-modal [title]="form.id ? 'Edit role' : 'Add role'" size="lg" (closed)="form = null">
        <form id="rf" (ngSubmit)="save()">
          @if (!form.id && templates().length) {
            <div class="mb-3"><label class="form-label" for="rt">Start from a template</label>
              <select id="rt" class="form-select" name="template" [ngModel]="''" (ngModelChange)="useTemplate($event)">
                <option value="">Blank role</option>
                @for (t of templates(); track t.name) { <option [value]="t.name">{{ t.name }}</option> }
              </select>
              @if (templateNote) { <div class="form-text">{{ templateNote }}</div> }
            </div>
          }
          <div class="row g-3 mb-3">
            <div class="col-md-6"><label class="form-label" for="rn">Name</label>
              <input id="rn" class="form-control" name="name" [(ngModel)]="form.name" required [disabled]="!!form.is_system"></div>
            <div class="col-md-6 d-flex align-items-end"><div class="form-check">
              <input id="ral" class="form-check-input" type="checkbox" name="all" [(ngModel)]="form.all_locations">
              <label class="form-check-label" for="ral">Access to all locations</label></div></div>
            <div class="col-md-6"><label class="form-label" for="rd">Department</label>
              <select id="rd" class="form-select" name="department" [(ngModel)]="form.department">
                <option [ngValue]="null">None</option>
                @for (d of departmentList; track d[0]) { <option [ngValue]="d[0]">{{ d[1] }}</option> }
              </select>
              <div class="form-text">Groups labour hours and cost in reports.</div></div>
          </div>
          <table class="table table-sm align-middle">
            <tbody>
              @for (p of permissions(); track p.code) {
                <tr><td style="width: 2rem"><input class="form-check-input" type="checkbox" [id]="'p' + p.code" [checked]="form.permissions.includes(p.code)" (change)="toggle(p.code)"></td>
                  <td><label [for]="'p' + p.code"><code>{{ p.code }}</code><div class="small text-secondary">{{ p.description }}</div></label></td></tr>
              }
            </tbody>
          </table>
        </form>
        <div footer>
          @if (form.id && !form.is_system) { <button class="btn btn-outline-danger me-auto" (click)="remove()">Delete</button> }
          <button class="btn btn-secondary" (click)="form = null">Cancel</button><button class="btn btn-primary" form="rf">Save</button></div>
      </app-modal>
    }`,
})
export class RolesPage implements OnInit {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  ctx = inject(AdminContext);
  permissions = signal<Permission[]>([]);
  templates = signal<RoleTemplate[]>([]);
  departments: Record<Department, string> = { front_of_house: 'Front of house', back_of_house: 'Back of house', management: 'Management' };
  departmentList = Object.entries(this.departments) as [Department, string][];
  form: { id?: string; name: string; permissions: string[]; all_locations: boolean; is_system?: boolean; department: Department | null } | null = null;
  templateNote = '';

  async ngOnInit() {
    const [perms, templates] = await Promise.all([
      this.api.get<Permission[]>('/permissions'), this.api.get<RoleTemplate[]>('/roles/templates').catch(() => [] as RoleTemplate[]),
    ]);
    this.permissions.set(perms);
    this.templates.set(templates);
  }

  edit(r?: Role) {
    this.templateNote = '';
    this.form = r ? { id: r.id, name: r.name, permissions: [...r.permissions], all_locations: r.all_locations, is_system: r.is_system, department: r.department }
      : { name: '', permissions: ['pos.access', 'orders.create'], all_locations: false, department: null };
  }
  useTemplate(name: string) {
    const t = this.templates().find((x) => x.name === name);
    if (!this.form || this.form.id) return;
    if (!t) { this.edit(); return; }
    this.form = { name: t.name, permissions: [...t.permissions], all_locations: t.all_locations, department: t.department };
    this.templateNote = t.description + ' Adjust anything before saving.';
  }
  toggle(code: string) {
    if (!this.form) return;
    const ps = this.form.permissions;
    this.form.permissions = ps.includes(code) ? ps.filter((x) => x !== code) : [...ps, code];
  }
  async save() {
    if (!this.form) return;
    const { id, is_system, ...body } = this.form;
    try {
      if (id) await this.api.patch(`/roles/${id}`, is_system ? { permissions: body.permissions, all_locations: body.all_locations, department: body.department } : body);
      else await this.api.post('/roles', body);
      this.form = null;
      await this.ctx.load(true);
      this.toasts.success('Role saved');
    } catch (e) { this.toasts.error(e); }
  }
  async remove() {
    if (!this.form?.id || !confirm('Delete this role?')) return;
    try { await this.api.delete(`/roles/${this.form.id}`); this.form = null; await this.ctx.load(true); } catch (e) { this.toasts.error(e); }
  }
}
