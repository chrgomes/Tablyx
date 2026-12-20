import { DatePipe } from '@angular/common';
import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api } from '../../core/api';
import { PlatformSession } from '../../core/platform-session';
import { Modal } from '../../shared/modal';
import { Toasts } from '../../shared/toast';
import { ROLE_TEXT, StaffUser } from '../platform-models';

/** Tablyx staff accounts (owners only). New users set up their authenticator app at their first sign-in. */
@Component({
  selector: 'app-platform-staff',
  imports: [FormsModule, DatePipe, Modal],
  template: `
    <div class="d-flex align-items-center mb-3"><h1 class="h4 mb-0 me-auto">Platform staff</h1>
      <button class="btn btn-outline-brand" (click)="adding.set(true)"><i class="bi bi-person-plus me-1"></i>Add</button></div>
    <div class="card"><div class="table-responsive"><table class="table align-middle mb-0" data-testid="platform-staff">
      <thead class="small text-secondary"><tr><th>Name</th><th>Role</th><th>Two-step</th><th>Last sign-in</th><th></th></tr></thead>
      <tbody>
        @for (u of users(); track u.id) {
          <tr [class.text-secondary]="!u.is_active" [attr.data-user]="u.email">
            <td><span class="fw-semibold">{{ u.name }}</span> @if (u.id === me) { <span class="badge text-bg-light border">you</span> }
              <div class="small">{{ u.email }}</div></td>
            <td><select class="form-select form-select-sm w-auto" [value]="u.role" (change)="patch(u, { role: $any($event.target).value })" [disabled]="u.id === me" aria-label="Role">
              @for (r of roles; track r[0]) { <option [value]="r[0]">{{ r[1] }}</option> }</select></td>
            <td class="small">@if (u.two_step) { <i class="bi bi-shield-check text-success"></i> On · {{ u.recovery_codes_left }} recovery codes left }
              @else { <span class="text-secondary">Set up at next sign-in</span> }</td>
            <td class="small">{{ u.last_login_at ? (u.last_login_at | date: 'short') : 'Never' }}</td>
            <td class="text-end text-nowrap">
              @if (u.two_step) { <button class="btn btn-sm btn-outline-secondary me-1" (click)="reset(u)">Reset two-step</button> }
              @if (u.id !== me) { <button class="btn btn-sm" [class]="u.is_active ? 'btn-outline-danger' : 'btn-outline-success'"
                (click)="patch(u, { is_active: !u.is_active })">{{ u.is_active ? 'Deactivate' : 'Reactivate' }}</button> }
            </td>
          </tr>
        }
      </tbody></table></div></div>
    <p class="small text-secondary mt-2">Owners can do everything. Support can view restaurants and add notes. Billing can also change plans and allowances.
      Role changes and deactivation end the user's sessions at once.</p>

    @if (adding()) {
      <app-modal title="Add a platform user" (closed)="adding.set(false)">
        <form id="staffForm" (ngSubmit)="add()" #f="ngForm">
          <div class="mb-2"><label class="form-label" for="sn">Name</label><input id="sn" class="form-control" name="name" [(ngModel)]="m.name" required></div>
          <div class="mb-2"><label class="form-label" for="se">Email</label><input id="se" class="form-control" type="email" name="email" [(ngModel)]="m.email" required email></div>
          <div class="mb-2"><label class="form-label" for="sr">Role</label><select id="sr" class="form-select" name="role" [(ngModel)]="m.role">
            @for (r of roles; track r[0]) { <option [value]="r[0]">{{ r[1] }}</option> }</select></div>
          <div class="mb-2"><label class="form-label" for="sp">Temporary password</label>
            <input id="sp" class="form-control" type="password" name="password" [(ngModel)]="m.password" required minlength="12" autocomplete="new-password">
            <div class="form-text">At least 12 characters. Give it to them privately; they set up their authenticator app at first sign-in.</div></div>
        </form>
        <div footer><button class="btn btn-outline-secondary" (click)="adding.set(false)">Cancel</button>
          <button class="btn btn-brand" form="staffForm" [disabled]="busy() || f.invalid">Add</button></div>
      </app-modal>
    }
    @if (resetting(); as u) {
      <app-modal title="Reset two-step sign-in" (closed)="resetting.set(null)">
        <p class="small">{{ u.name }} is signed out and sets up a new authenticator app at the next sign-in. Use this for a lost phone.</p>
        <label class="form-label small" for="rr">Reason</label><input id="rr" class="form-control" [(ngModel)]="reason" minlength="5">
        <div footer><button class="btn btn-outline-secondary" (click)="resetting.set(null)">Cancel</button>
          <button class="btn btn-danger" [disabled]="busy() || reason.trim().length < 5" (click)="confirmReset(u)">Reset</button></div>
      </app-modal>
    }`,
})
export class PlatformStaffPage {
  private api = inject(Api).platform;
  private toasts = inject(Toasts);
  me = inject(PlatformSession).me()?.id;
  users = signal<StaffUser[]>([]);
  roles = Object.entries(ROLE_TEXT);
  adding = signal(false);
  resetting = signal<StaffUser | null>(null);
  busy = signal(false);
  reason = '';
  m = { name: '', email: '', role: 'support', password: '' };

  constructor() { void this.load(); }
  async load() { try { this.users.set(await this.api.get<StaffUser[]>('/platform/staff')); } catch (e) { this.toasts.error(e); } }

  private async run(fn: () => Promise<unknown>, msg: string) {
    this.busy.set(true);
    try { await fn(); this.toasts.success(msg); await this.load(); return true; }
    catch (e) { this.toasts.error(e); await this.load(); return false; }
    finally { this.busy.set(false); }
  }
  async add() {
    if (await this.run(() => this.api.post('/platform/staff', this.m), 'Platform user added')) {
      this.adding.set(false); this.m = { name: '', email: '', role: 'support', password: '' };
    }
  }
  patch(u: StaffUser, body: Partial<StaffUser>) { void this.run(() => this.api.patch(`/platform/staff/${u.id}`, body), 'Saved'); }
  reset(u: StaffUser) { this.reason = ''; this.resetting.set(u); }
  async confirmReset(u: StaffUser) {
    if (await this.run(() => this.api.post(`/platform/staff/${u.id}/reset-two-step`, { reason: this.reason.trim() }), 'Two-step sign-in reset')) this.resetting.set(null);
  }
}
