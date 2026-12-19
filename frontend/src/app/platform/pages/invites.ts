import { DatePipe } from '@angular/common';
import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { Api } from '../../core/api';
import { Modal } from '../../shared/modal';
import { Toasts } from '../../shared/toast';
import { INVITE_BADGE, Invite, Plan } from '../platform-models';

function inDays(n: number): string {
  const d = new Date();
  d.setDate(d.getDate() + n);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

/** Beta invites (Phase 8a.1): sign-up is by invitation. Each link creates one restaurant on the chosen plan, free until a date. */
@Component({
  selector: 'app-platform-invites',
  imports: [FormsModule, DatePipe, RouterLink, Modal],
  template: `
    <div class="d-flex align-items-center mb-3"><h1 class="h4 mb-0 me-auto">Beta invites</h1>
      <button class="btn btn-brand" (click)="open()" data-testid="new-invite"><i class="bi bi-envelope-plus me-1"></i>New invite</button></div>
    <p class="small text-secondary">Sign-up is by invitation while Tablyx is in beta. Each link creates one restaurant, on the plan you pick,
      free until the date you set. Send the link yourself; it is shown only once.</p>
    <div class="d-flex gap-2 mb-2">
      <select class="form-select w-auto" [(ngModel)]="status" (change)="load()" aria-label="Status">
        <option value="">Any status</option>@for (s of statuses; track s) { <option [value]="s">{{ s }}</option> }</select>
    </div>
    <div class="card"><div class="table-responsive"><table class="table align-middle mb-0" data-testid="invites">
      <thead class="small text-secondary"><tr><th>For</th><th>Plan</th><th>Free until</th><th>Status</th><th>Created</th><th></th></tr></thead>
      <tbody>
        @for (i of rows(); track i.id) {
          <tr [attr.data-invite]="i.id">
            <td>{{ i.email ?? 'Anyone with the link' }}@if (i.note) { <div class="small text-secondary">{{ i.note }}</div> }</td>
            <td class="text-capitalize">{{ i.plan_code }}</td>
            <td>{{ i.free_until | date: 'mediumDate' }}</td>
            <td><span class="badge" [class]="badge[i.status]">{{ i.status }}</span>
              @if (i.status === 'pending') { <div class="small text-secondary">Link expires {{ i.expires_at | date: 'short' }}</div> }
              @if (i.status === 'used' && i.used_tenant_id) { <div class="small"><a class="text-brand" [routerLink]="['/platform/tenants', i.used_tenant_id]">{{ i.used_tenant_name ?? 'Restaurant' }}</a></div> }
              @if (i.status === 'revoked') { <div class="small text-secondary">{{ i.revoke_reason }}</div> }</td>
            <td class="small">{{ i.created_at | date: 'short' }}<div class="text-secondary">{{ i.created_by_name }}</div></td>
            <td class="text-end">@if (i.status === 'pending') { <button class="btn btn-sm btn-outline-danger" (click)="revoking.set(i); reason = ''">Withdraw</button> }</td>
          </tr>
        } @empty { <tr><td colspan="6" class="text-secondary small">No invites yet.</td></tr> }
      </tbody></table></div></div>

    @if (creating()) {
      <app-modal title="New beta invite" (closed)="creating.set(false)">
        <form id="inviteForm" (ngSubmit)="create()" #f="ngForm">
          <div class="mb-2"><label class="form-label" for="ie">Email (optional)</label>
            <input id="ie" class="form-control" type="email" name="email" [(ngModel)]="m.email" email>
            <div class="form-text">With an email, only that person can use the link. Leave empty for anyone who has the link.</div></div>
          <div class="mb-2"><label class="form-label" for="ip">Plan</label>
            <select id="ip" class="form-select" name="plan_code" [(ngModel)]="m.plan_code">
              @for (p of plans(); track p.code) { <option [value]="p.code">{{ p.name }}</option> }</select></div>
          <div class="row g-2 mb-2">
            <div class="col"><label class="form-label" for="if">Free until</label>
              <input id="if" class="form-control" type="date" name="free_until" [(ngModel)]="m.free_until" [min]="tomorrow" required></div>
            <div class="col"><label class="form-label" for="iv">Link valid for (days)</label>
              <input id="iv" class="form-control" type="number" name="valid_days" [(ngModel)]="m.valid_days" min="1" max="90" required></div>
          </div>
          <div class="mb-2"><label class="form-label" for="in">Note (optional)</label>
            <input id="in" class="form-control" name="note" [(ngModel)]="m.note" maxlength="300" placeholder="e.g. Patio pilot, met at the trade show"></div>
        </form>
        <div footer><button class="btn btn-outline-secondary" (click)="creating.set(false)">Cancel</button>
          <button class="btn btn-brand" form="inviteForm" [disabled]="busy() || f.invalid">Create link</button></div>
      </app-modal>
    }
    @if (created(); as c) {
      <app-modal title="Invite link" (closed)="created.set(null)">
        <p class="small">Send this link to {{ c.email ?? 'the tester' }}. <strong>It is shown only once</strong>; withdraw it and make a new one if it is lost.</p>
        <div class="input-group"><input class="form-control font-monospace small" readonly [value]="link(c)" data-testid="invite-link" aria-label="Invite link">
          <button class="btn btn-outline-brand" (click)="copy(c)"><i class="bi bi-clipboard me-1"></i>Copy</button></div>
        <p class="small text-secondary mt-2 mb-0">Works until {{ c.expires_at | date: 'short' }}. The restaurant is free on {{ c.plan_code }} until {{ c.free_until | date: 'mediumDate' }}.</p>
        <div footer><button class="btn btn-brand" (click)="created.set(null)">Done</button></div>
      </app-modal>
    }
    @if (revoking(); as i) {
      <app-modal title="Withdraw invite" (closed)="revoking.set(null)">
        <p class="small">The link stops working at once.</p>
        <label class="form-label small" for="rr">Reason</label><input id="rr" class="form-control" [(ngModel)]="reason">
        <div footer><button class="btn btn-outline-secondary" (click)="revoking.set(null)">Cancel</button>
          <button class="btn btn-danger" [disabled]="busy() || reason.trim().length < 5" (click)="revoke(i)">Withdraw</button></div>
      </app-modal>
    }`,
})
export class InvitesPage {
  private api = inject(Api).platform;
  private toasts = inject(Toasts);
  rows = signal<Invite[]>([]);
  plans = signal<Plan[]>([]);
  statuses = ['pending', 'used', 'expired', 'revoked'];
  badge = INVITE_BADGE;
  status = '';
  creating = signal(false);
  created = signal<Invite | null>(null);
  revoking = signal<Invite | null>(null);
  busy = signal(false);
  reason = '';
  tomorrow = inDays(1);
  m = this.blank();

  constructor() { void this.load(); }
  private blank() { return { email: '', plan_code: 'group', free_until: inDays(90), valid_days: 14, note: '' }; }
  async load() {
    try { this.rows.set(await this.api.get<Invite[]>('/platform/invites', { status: this.status || null })); }
    catch (e) { this.toasts.error(e); }
  }
  async open() {
    this.m = this.blank();
    this.creating.set(true);
    if (!this.plans().length) {
      try { this.plans.set((await this.api.get<{ plans: Plan[] }>('/platform/plans')).plans.filter((p) => p.is_active)); } catch (e) { this.toasts.error(e); }
    }
  }
  link(i: Invite): string { return `${location.origin}/admin/register?invite=${i.token}`; }
  async copy(i: Invite) {
    try { await navigator.clipboard.writeText(this.link(i)); this.toasts.success('Link copied'); }
    catch { this.toasts.error(new Error('Copy did not work: select the link and copy it')); }
  }
  async create() {
    this.busy.set(true);
    try {
      const body = { ...this.m, email: this.m.email.trim() || null, note: this.m.note.trim() || null };
      this.created.set(await this.api.post<Invite>('/platform/invites', body));
      this.creating.set(false);
      await this.load();
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }
  async revoke(i: Invite) {
    this.busy.set(true);
    try {
      await this.api.post(`/platform/invites/${i.id}/revoke`, { reason: this.reason.trim() });
      this.toasts.success('Invite withdrawn'); this.revoking.set(null); await this.load();
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }
}
