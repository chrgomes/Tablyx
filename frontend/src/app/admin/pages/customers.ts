import { DatePipe } from '@angular/common';
import { ChangeDetectorRef, Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api, openBlob } from '../../core/api';
import { AdminSession } from '../../core/admin-session';
import { Product } from '../../core/models';
import {
  CustomerAddress, CustomerDetail, CustomerOrder, CustomerRow, DIETARY, LoyaltyEvent, LoyaltyProgram, Segment, customerName,
} from '../../core/phase6';
import { Modal } from '../../shared/modal';
import { MoneyPipe, toCents } from '../../shared/money';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

type Form = { id?: string; first_name: string; last_name: string; email: string; phone: string; marketing_opt_in: boolean; birthday: string; tags: string; dietary_tags: string[]; preferences: string; is_active: boolean; has_account?: boolean };

@Component({
  selector: 'app-customers',
  imports: [FormsModule, Modal, MoneyPipe, DatePipe],
  template: `
    <div class="d-flex align-items-center mb-3 gap-2 flex-wrap">
      <h1 class="h3 me-auto mb-0">Customers</h1>
      @if (canManage) {
        <button class="btn btn-outline-secondary" (click)="openProgram()"><i class="bi bi-award me-1"></i>Loyalty program</button>
        <button class="btn btn-outline-secondary" (click)="exportCsv()" title="Only customers who gave marketing consent"><i class="bi bi-download me-1"></i>Marketing list</button>
        <button class="btn btn-primary" (click)="edit()"><i class="bi bi-plus-lg me-1"></i>Customer</button>
      }
    </div>
    <div class="row g-3">
      <div class="col-lg-3">
        <div class="list-group">
          @for (s of segments(); track s.key) {
            <button class="list-group-item list-group-item-action d-flex justify-content-between" [class.active]="segment === s.key" (click)="segment = s.key; page = 0; load()">
              {{ s.label }}<span class="badge rounded-pill" [class]="segment === s.key ? 'text-bg-light' : 'text-bg-secondary'">{{ s.count }}</span></button>
          }
        </div>
      </div>
      <div class="col-lg-9">
        <div class="d-flex gap-2 mb-2">
          <input class="form-control" placeholder="Search name, email or phone" [(ngModel)]="q" (keyup.enter)="page = 0; load()" aria-label="Search">
          <select class="form-select w-auto" [(ngModel)]="sort" (ngModelChange)="load()" aria-label="Sort">
            <option value="recent">Newest</option><option value="last_visit">Last visit</option><option value="visits">Most visits</option><option value="spend">Top spend</option><option value="name">Name</option></select>
          <button class="btn btn-outline-secondary" (click)="page = 0; load()" aria-label="Search"><i class="bi bi-search"></i></button>
        </div>
        <div class="table-responsive"><table class="table table-hover align-middle">
          <thead><tr><th>Customer</th><th>Contact</th><th class="text-end">Visits</th><th class="text-end">Spent</th><th>Last visit</th><th></th></tr></thead>
          <tbody>@for (c of rows(); track c.id) {
            <tr role="button" (click)="open(c.id)">
              <td class="fw-semibold">{{ name(c) }}
                @if (c.has_account) { <i class="bi bi-person-check text-success ms-1" title="Online account"></i> }
                @if (c.rewards_available) { <span class="badge text-bg-success ms-1"><i class="bi bi-gift"></i> {{ c.rewards_available }}</span> }
                @for (t of c.tags; track t) { <span class="badge text-bg-light border ms-1">{{ t }}</span> }</td>
              <td class="small">{{ c.email }}<br><span class="text-secondary">{{ c.phone }}</span></td>
              <td class="text-end">{{ c.visit_count }}</td><td class="text-end">{{ c.total_spent_cents | money }}</td>
              <td class="small">{{ c.last_visit_at | date: 'MMM d, y' }}</td>
              <td>@if (c.marketing_opt_in) { <i class="bi bi-envelope-check text-success" title="Marketing consent"></i> }</td></tr>
          } @empty { <tr><td colspan="6" class="text-center text-secondary py-4">No customers</td></tr> }</tbody>
        </table></div>
        <div class="d-flex align-items-center gap-2"><span class="text-secondary small me-auto">{{ total() }} customers</span>
          <button class="btn btn-sm btn-outline-secondary" [disabled]="page === 0" (click)="page = page - 1; load()">Previous</button>
          <button class="btn btn-sm btn-outline-secondary" [disabled]="(page + 1) * 50 >= total()" (click)="page = page + 1; load()">Next</button></div>
      </div>
    </div>

    @if (detail(); as d) {
      <app-modal [title]="name(d)" size="xl" (closed)="detail.set(null)">
        <div class="row g-3">
          <div class="col-md-4">
            <div class="mb-2">@if (d.email) { <div><i class="bi bi-envelope me-1"></i>{{ d.email }}</div> }@if (d.phone) { <div><i class="bi bi-telephone me-1"></i>{{ d.phone }}</div> }</div>
            <div class="small text-secondary mb-2">Since {{ d.created_at | date: 'MMM y' }} · from {{ d.source }}@if (d.has_account) { · online account }</div>
            <div class="small mb-2">Marketing: @if (d.marketing_opt_in) { <span class="text-success">consented {{ d.marketing_consent_at | date: 'MMM d, y' }} ({{ d.marketing_consent_source }})</span> } @else { <span class="text-secondary">no consent</span> }</div>
            @if (d.birthday) { <div class="small"><i class="bi bi-cake2 me-1"></i>{{ d.birthday }}</div> }
            @if (d.dietary_tags.length) { <div class="mt-1">@for (t of d.dietary_tags; track t) { <span class="badge text-bg-info me-1">{{ t.replace('_', ' ') }}</span> }</div> }
            @if (d.preferences) { <div class="small mt-2 fst-italic">“{{ d.preferences }}”</div> }
            <div class="row g-2 mt-2 text-center">
              <div class="col-6"><div class="border rounded p-2"><div class="fs-5">{{ d.stats.visit_count }}</div><div class="small text-secondary">visits</div></div></div>
              <div class="col-6"><div class="border rounded p-2"><div class="fs-5">{{ d.stats.total_spent_cents | money }}</div><div class="small text-secondary">spent</div></div></div>
              <div class="col-6"><div class="border rounded p-2"><div class="fs-5">{{ d.stats.average_order_cents | money }}</div><div class="small text-secondary">avg order</div></div></div>
              <div class="col-6"><div class="border rounded p-2"><div class="fs-5">{{ d.stats.visits_per_month ?? '—' }}</div><div class="small text-secondary">visits / month</div></div></div>
            </div>
            @if (d.loyalty; as l) {
              <div class="card mt-3"><div class="card-body py-2">
                <div class="fw-semibold mb-1"><i class="bi bi-award me-1"></i>Stamp card</div>
                <div class="stamps mb-1">@for (s of range(l.stamps_required); track s) { <i class="bi" [class]="s < l.stamps ? 'bi-circle-fill text-success' : 'bi-circle text-secondary'"></i> }</div>
                <div class="small">{{ l.stamps }} / {{ l.stamps_required }} · <strong>{{ l.rewards_available }}</strong> reward(s) ready · {{ l.rewards_redeemed }} used</div>
                @if (canManage) { <button class="btn btn-sm btn-link px-0" (click)="adjust = { stamps: 0, rewards: 0, note: '' }">Adjust stamps</button> }
              </div></div>
            }
            @if (canManage) { <button class="btn btn-outline-primary btn-sm mt-3" (click)="edit(d)"><i class="bi bi-pencil me-1"></i>Edit profile</button> }
          </div>
          <div class="col-md-8">
            <ul class="nav nav-pills nav-sm mb-2">
              @for (t of ['notes', 'orders', 'addresses', 'loyalty']; track t) { <li class="nav-item"><a class="nav-link py-1" role="button" [class.active]="dtab === t" (click)="dtab = t">{{ t[0].toUpperCase() + t.slice(1) }}</a></li> }
            </ul>
            @switch (dtab) {
              @case ('notes') {
                @if (canManage) {
                  <div class="input-group mb-2"><input class="form-control" placeholder="Add a note (e.g. allergy, preference)" [(ngModel)]="noteText" aria-label="Note">
                    <div class="input-group-text"><input class="form-check-input mt-0 me-1" type="checkbox" [(ngModel)]="notePinned" id="np"><label for="np" class="small">Show on POS</label></div>
                    <button class="btn btn-primary" (click)="addNote()" [disabled]="!noteText.trim()">Add</button></div>
                }
                @for (n of d.notes; track n.id) {
                  <div class="border rounded p-2 mb-2" [class.border-warning]="n.pinned"><div>@if (n.pinned) { <i class="bi bi-pin-angle-fill text-warning me-1"></i> }{{ n.body }}</div>
                    <div class="small text-secondary d-flex">{{ n.employee_name }} · {{ n.created_at | date: 'MMM d, y h:mm a' }}
                      @if (canManage) { <a role="button" class="ms-auto text-danger" (click)="deleteNote(n.id)">Delete</a> }</div></div>
                } @empty { <p class="text-secondary">No notes.</p> }
              }
              @case ('orders') {
                <table class="table table-sm"><thead><tr><th>Order</th><th>Date</th><th>Channel</th><th class="text-end">Items</th><th class="text-end">Total</th><th>Status</th></tr></thead>
                  <tbody>@for (o of orders(); track o.id) {
                    <tr><td>#{{ o.order_number }} @if (o.loyalty_reward) { <i class="bi bi-gift text-success" title="Reward used"></i> }</td><td class="small">{{ o.opened_at | date: 'MMM d, y' }}</td>
                      <td class="small">{{ o.channel }} · {{ ctx.locationName(o.location_id) }}</td><td class="text-end">{{ o.item_count }}</td><td class="text-end">{{ o.total_cents | money }}</td>
                      <td class="small">{{ o.status }} / {{ o.payment_status }}</td></tr>
                  } @empty { <tr><td colspan="6" class="text-secondary text-center">No orders yet</td></tr> }</tbody></table>
              }
              @case ('addresses') {
                @for (a of d.addresses; track a.id) {
                  <div class="border rounded p-2 mb-2 d-flex"><div><strong>{{ a.label || 'Address' }}</strong> @if (a.is_default) { <span class="badge text-bg-secondary">default</span> }<br>
                    {{ a.line1 }}@if (a.line2) { <span>, {{ a.line2 }}</span> }, {{ a.city }} {{ a.province }} {{ a.postal_code }}@if (a.instructions) { <div class="small text-secondary">{{ a.instructions }}</div> }</div>
                    @if (canManage) { <div class="ms-auto"><button class="btn btn-sm btn-link" (click)="addr = { ...a }">Edit</button><button class="btn btn-sm btn-link text-danger" (click)="deleteAddress(a.id!)">Delete</button></div> }</div>
                } @empty { <p class="text-secondary">No saved addresses.</p> }
                @if (canManage) { <button class="btn btn-sm btn-outline-secondary" (click)="addr = { label: '', line1: '', line2: '', city: '', province: 'ON', postal_code: '', instructions: '', is_default: !d.addresses.length }"><i class="bi bi-plus-lg"></i> Address</button> }
              }
              @case ('loyalty') {
                <table class="table table-sm"><thead><tr><th>When</th><th>Event</th><th class="text-end">Stamps</th><th class="text-end">Rewards</th><th>Note</th></tr></thead>
                  <tbody>@for (e of loyalty(); track e.id) {
                    <tr><td class="small">{{ e.created_at | date: 'MMM d, y h:mm a' }}</td><td>{{ e.kind }}</td><td class="text-end">{{ e.stamps > 0 ? '+' : '' }}{{ e.stamps }}</td><td class="text-end">{{ e.rewards > 0 ? '+' : '' }}{{ e.rewards }}</td><td class="small">{{ e.note }}</td></tr>
                  } @empty { <tr><td colspan="5" class="text-secondary text-center">No stamps yet</td></tr> }</tbody></table>
              }
            }
          </div>
        </div>
        <div footer><button class="btn btn-secondary" (click)="detail.set(null)">Close</button></div>
      </app-modal>
    }

    @if (form; as f) {
      <app-modal [title]="f.id ? 'Edit customer' : 'New customer'" size="lg" (closed)="form = null">
        <form id="cf" class="row g-3" (ngSubmit)="save()">
          <div class="col-md-6"><label class="form-label" for="c1">First name</label><input id="c1" class="form-control" name="fn" [(ngModel)]="f.first_name" required></div>
          <div class="col-md-6"><label class="form-label" for="c2">Last name</label><input id="c2" class="form-control" name="ln" [(ngModel)]="f.last_name"></div>
          <div class="col-md-6"><label class="form-label" for="c3">Email</label><input id="c3" class="form-control" type="email" name="em" [(ngModel)]="f.email" [disabled]="!!f.has_account">
            @if (f.has_account) { <div class="form-text">Customers change the email they sign in with themselves.</div> }</div>
          <div class="col-md-6"><label class="form-label" for="c4">Phone</label><input id="c4" class="form-control" type="tel" name="ph" [(ngModel)]="f.phone"></div>
          <div class="col-md-4"><label class="form-label" for="c5">Birthday (MM-DD)</label><input id="c5" class="form-control" name="bd" [(ngModel)]="f.birthday" pattern="(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])" placeholder="03-21"></div>
          <div class="col-md-8"><label class="form-label" for="c6">Tags (comma separated)</label><input id="c6" class="form-control" name="tg" [(ngModel)]="f.tags" placeholder="vip, office lunch"></div>
          <div class="col-12"><label class="form-label">Dietary needs</label><div>
            @for (t of dietary; track t) { <div class="form-check form-check-inline"><input class="form-check-input" type="checkbox" [id]="'d' + t" [checked]="f.dietary_tags.includes(t)" (change)="toggle(f.dietary_tags, t)"><label class="form-check-label" [for]="'d' + t">{{ t.replace('_', ' ') }}</label></div> }</div></div>
          <div class="col-12"><label class="form-label" for="c7">Preferences</label><input id="c7" class="form-control" name="pr" [(ngModel)]="f.preferences" maxlength="500" placeholder="Booth seating, extra napkins…"></div>
          <div class="col-12 form-check ms-2"><input id="c8" class="form-check-input" type="checkbox" name="mk" [(ngModel)]="f.marketing_opt_in"><label class="form-check-label" for="c8">The customer agreed to receive marketing messages (express consent)</label></div>
          @if (f.id) { <div class="col-12 form-check ms-2"><input id="c9" class="form-check-input" type="checkbox" name="ac" [(ngModel)]="f.is_active"><label class="form-check-label" for="c9">Active</label></div> }
        </form>
        <div footer><button class="btn btn-secondary" (click)="form = null">Cancel</button><button class="btn btn-primary" form="cf">Save</button></div>
      </app-modal>
    }

    @if (addr; as a) {
      <app-modal [title]="a.id ? 'Edit address' : 'New address'" (closed)="addr = null">
        <form id="adf" class="row g-2" (ngSubmit)="saveAddress()">
          <div class="col-12"><label class="form-label" for="ad0">Label</label><input id="ad0" class="form-control" name="l" [(ngModel)]="a.label" placeholder="Home, Office"></div>
          <div class="col-12"><label class="form-label" for="ad1">Street</label><input id="ad1" class="form-control" name="l1" [(ngModel)]="a.line1" required></div>
          <div class="col-12"><input class="form-control" name="l2" [(ngModel)]="a.line2" placeholder="Unit, floor" aria-label="Line 2"></div>
          <div class="col-6"><label class="form-label" for="ad3">City</label><input id="ad3" class="form-control" name="c" [(ngModel)]="a.city" required></div>
          <div class="col-2"><label class="form-label" for="ad4">Prov.</label><input id="ad4" class="form-control" name="p" [(ngModel)]="a.province" required maxlength="2"></div>
          <div class="col-4"><label class="form-label" for="ad5">Postal code</label><input id="ad5" class="form-control" name="pc" [(ngModel)]="a.postal_code" required></div>
          <div class="col-12"><label class="form-label" for="ad6">Instructions</label><input id="ad6" class="form-control" name="i" [(ngModel)]="a.instructions"></div>
          <div class="col-12 form-check ms-2"><input id="ad7" class="form-check-input" type="checkbox" name="d" [(ngModel)]="a.is_default"><label class="form-check-label" for="ad7">Default</label></div>
        </form>
        <div footer><button class="btn btn-secondary" (click)="addr = null">Cancel</button><button class="btn btn-primary" form="adf">Save</button></div>
      </app-modal>
    }

    @if (adjust; as j) {
      <app-modal title="Adjust stamp card" size="sm" (closed)="adjust = null">
        <div class="row g-2">
          <div class="col-6"><label class="form-label" for="j1">Stamps ±</label><input id="j1" class="form-control" type="number" [(ngModel)]="j.stamps"></div>
          <div class="col-6"><label class="form-label" for="j2">Rewards ±</label><input id="j2" class="form-control" type="number" [(ngModel)]="j.rewards"></div>
          <div class="col-12"><label class="form-label" for="j3">Reason</label><input id="j3" class="form-control" [(ngModel)]="j.note" placeholder="Paper card brought in"></div>
        </div>
        <div footer><button class="btn btn-secondary" (click)="adjust = null">Cancel</button><button class="btn btn-primary" [disabled]="!j.note.trim()" (click)="saveAdjust()">Save</button></div>
      </app-modal>
    }

    @if (program; as p) {
      <app-modal title="Loyalty program" size="lg" (closed)="program = null">
        <div class="row g-3">
          <div class="col-12 form-check form-switch ms-2"><input id="l0" class="form-check-input" type="checkbox" [(ngModel)]="p.enabled"><label class="form-check-label" for="l0">Stamp card is on</label></div>
          <div class="col-md-6"><label class="form-label" for="l1">Name</label><input id="l1" class="form-control" [(ngModel)]="p.name"></div>
          <div class="col-md-3"><label class="form-label" for="l2">Stamps for a reward</label><input id="l2" class="form-control" type="number" min="2" max="50" [(ngModel)]="p.stamps_required"></div>
          <div class="col-md-3"><label class="form-label" for="l3">Minimum spend ($)</label><input id="l3" class="form-control" type="number" min="0" step="0.01" [(ngModel)]="minSpend"></div>
          <div class="col-12 form-text mt-0">One stamp per visit (an order paid in full, before tax, after discounts, at least the minimum spend). Fully refunded visits lose their stamp.</div>
          <div class="col-md-4"><label class="form-label" for="l4">Reward</label>
            <select id="l4" class="form-select" [(ngModel)]="p.reward_type"><option value="free_item">Free item</option><option value="amount">Amount off</option><option value="percent">Percent off</option></select></div>
          <div class="col-md-4"><label class="form-label" for="l5">{{ p.reward_type === 'percent' ? 'Percent' : p.reward_type === 'amount' ? 'Amount ($)' : 'Worth at most ($, 0 = no cap)' }}</label>
            <input id="l5" class="form-control" type="number" min="0" step="0.01" [(ngModel)]="rewardValue"></div>
          <div class="col-md-4"><label class="form-label" for="l6">Label on receipts</label><input id="l6" class="form-control" [(ngModel)]="p.reward_label"></div>
          @if (p.reward_type === 'free_item') {
            <div class="col-12"><label class="form-label">Products the reward can be used on (the cheapest on the order is free)</label>
              <div class="border rounded p-2" style="max-height: 12rem; overflow: auto">
                @for (pr of products(); track pr.id) { <div class="form-check"><input class="form-check-input" type="checkbox" [id]="'rp' + pr.id" [checked]="p.reward_product_ids.includes(pr.id)" (change)="toggle(p.reward_product_ids, pr.id)"><label class="form-check-label" [for]="'rp' + pr.id">{{ pr.name }}</label></div> }</div></div>
          }
          <div class="col-12"><label class="form-label">Where</label><div>
            <div class="form-check form-check-inline"><input class="form-check-input" type="checkbox" id="chp" [checked]="p.channels.includes('pos')" (change)="toggle(p.channels, 'pos')"><label class="form-check-label" for="chp">In the restaurant (POS)</label></div>
            <div class="form-check form-check-inline"><input class="form-check-input" type="checkbox" id="cho" [checked]="p.channels.includes('online')" (change)="toggle(p.channels, 'online')"><label class="form-check-label" for="cho">Online (signed-in customers)</label></div></div></div>
        </div>
        <div footer><button class="btn btn-secondary" (click)="program = null">Cancel</button><button class="btn btn-primary" (click)="saveProgram()">Save</button></div>
      </app-modal>
    }`,
  styles: `.stamps .bi { font-size: 1.1rem; margin-right: 2px; }`,
})
export class CustomersPage {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  private cdr = inject(ChangeDetectorRef);
  ctx = inject(AdminContext);
  canManage = inject(AdminSession).has('customers.manage');
  dietary = DIETARY;
  name = customerName;
  segments = signal<Segment[]>([]);
  rows = signal<CustomerRow[]>([]);
  total = signal(0);
  detail = signal<CustomerDetail | null>(null);
  orders = signal<CustomerOrder[]>([]);
  loyalty = signal<LoyaltyEvent[]>([]);
  products = signal<Product[]>([]);
  segment = 'all'; q = ''; sort = 'recent'; page = 0; dtab = 'notes';
  noteText = ''; notePinned = false;
  form: Form | null = null;
  addr: CustomerAddress | null = null;
  adjust: { stamps: number; rewards: number; note: string } | null = null;
  program: LoyaltyProgram | null = null;
  minSpend = 0; rewardValue = 0;

  constructor() { this.load(); }
  range = (n: number) => Array.from({ length: n }, (_, i) => i);
  toggle<T>(arr: T[], v: T) { const i = arr.indexOf(v); if (i >= 0) arr.splice(i, 1); else arr.push(v); }

  async load() {
    try {
      const [segs, page] = await Promise.all([
        this.api.get<Segment[]>('/customers/segments'),
        this.api.get<{ items: CustomerRow[]; total: number }>('/customers', { q: this.q.trim() || null, segment: this.segment, sort: this.sort, limit: 50, offset: this.page * 50 })]);
      this.segments.set(segs); this.rows.set(page.items); this.total.set(page.total);
    } catch (e) { this.toasts.error(e); }
  }
  async open(id: string) {
    try {
      const [d, o, l] = await Promise.all([this.api.get<CustomerDetail>(`/customers/${id}`), this.api.get<CustomerOrder[]>(`/customers/${id}/orders`), this.api.get<LoyaltyEvent[]>(`/customers/${id}/loyalty`)]);
      this.detail.set(d); this.orders.set(o); this.loyalty.set(l);
    } catch (e) { this.toasts.error(e); }
  }
  private refresh() { const d = this.detail(); if (d) this.open(d.id); this.load(); }

  edit(d?: CustomerDetail) {
    this.form = d ? { id: d.id, first_name: d.first_name, last_name: d.last_name ?? '', email: d.email ?? '', phone: d.phone ?? '', marketing_opt_in: d.marketing_opt_in, birthday: d.birthday ?? '', tags: d.tags.join(', '), dietary_tags: [...d.dietary_tags], preferences: d.preferences ?? '', is_active: d.is_active, has_account: d.has_account }
      : { first_name: '', last_name: '', email: '', phone: '', marketing_opt_in: false, birthday: '', tags: '', dietary_tags: [], preferences: '', is_active: true };
  }
  async save() {
    const f = this.form!;
    const body = { first_name: f.first_name, last_name: f.last_name || null, email: f.email || null, phone: f.phone || null, marketing_opt_in: f.marketing_opt_in, birthday: f.birthday || null,
      tags: f.tags.split(',').map((t) => t.trim()).filter(Boolean), dietary_tags: f.dietary_tags, preferences: f.preferences || null, is_active: f.is_active };
    try {
      const saved = f.id ? await this.api.patch<CustomerDetail>(`/customers/${f.id}`, body) : await this.api.post<CustomerDetail>('/customers', body);
      this.form = null; this.toasts.success('Customer saved');
      if (f.id) this.refresh(); else { this.load(); this.open(saved.id); }
    } catch (e) { this.toasts.error(e); }
  }
  async addNote() {
    try { await this.api.post(`/customers/${this.detail()!.id}/notes`, { body: this.noteText.trim(), pinned: this.notePinned }); this.noteText = ''; this.notePinned = false; this.refresh(); } catch (e) { this.toasts.error(e); }
  }
  async deleteNote(id: string) { try { await this.api.delete(`/customers/${this.detail()!.id}/notes/${id}`); this.refresh(); } catch (e) { this.toasts.error(e); } }
  async saveAddress() {
    const a = this.addr!; const cid = this.detail()!.id;
    const body = { label: a.label || null, line1: a.line1, line2: a.line2 || null, city: a.city, province: a.province, postal_code: a.postal_code, instructions: a.instructions || null, is_default: a.is_default };
    try {
      if (a.id) await this.api.patch(`/customers/${cid}/addresses/${a.id}`, body); else await this.api.post(`/customers/${cid}/addresses`, body);
      this.addr = null; this.refresh();
    } catch (e) { this.toasts.error(e); }
  }
  async deleteAddress(id: string) { try { await this.api.delete(`/customers/${this.detail()!.id}/addresses/${id}`); this.refresh(); } catch (e) { this.toasts.error(e); } }
  async saveAdjust() {
    try { await this.api.post(`/customers/${this.detail()!.id}/loyalty/adjust`, this.adjust); this.adjust = null; this.refresh(); } catch (e) { this.toasts.error(e); }
  }
  async exportCsv() {
    try { openBlob(await this.api.blob(`/customers/export.csv?segment=${this.segment === 'all' ? 'marketing' : this.segment}`), 'customers.csv'); } catch (e) { this.toasts.error(e); }
  }
  async openProgram() {
    try {
      const rid = this.ctx.restaurant()?.id;
      const [p, prods] = await Promise.all([this.api.get<LoyaltyProgram>('/loyalty/program'), rid ? this.api.get<Product[]>('/products', { restaurant_id: rid }) : Promise.resolve([])]);
      this.products.set(prods.filter((x) => x.is_active));
      this.program = { ...p, reward_product_ids: [...p.reward_product_ids], channels: [...p.channels] };
      this.minSpend = p.min_spend_cents / 100;
      this.rewardValue = p.reward_type === 'percent' ? p.reward_value : p.reward_value / 100;
    } catch (e) { this.toasts.error(e); }
  }
  async saveProgram() {
    const p = this.program!;
    const body = { ...p, min_spend_cents: toCents(this.minSpend), reward_value: p.reward_type === 'percent' ? Math.round(this.rewardValue) : toCents(this.rewardValue) };
    try { await this.api.put('/loyalty/program', body); this.program = null; this.cdr.markForCheck(); this.toasts.success('Loyalty program saved'); } catch (e) { this.toasts.error(e); }
  }
}
