import { DatePipe } from '@angular/common';
import { Component, OnInit, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api, toApiError } from '../core/api';
import { DENOMS, DRAWER_LABEL, Drawer } from '../core/phase6';
import { PosSession } from '../core/pos-session';
import { MoneyPipe, toCents } from '../shared/money';
import { Toasts } from '../shared/toast';
import { ApprovalDialog } from './approval-dialog';
import { isApprovalError } from './pos-store';

/** The cash drawer of this till: open it with a float, record pay-ins and pay-outs, and close it with a blind count. */
@Component({
  selector: 'app-pos-drawer',
  imports: [FormsModule, MoneyPipe, DatePipe, ApprovalDialog],
  template: `
    <div class="h-100 overflow-auto p-3"><div class="mx-auto" style="max-width: 760px">
      <h1 class="h4 mb-3"><i class="bi bi-safe me-2"></i>Cash drawer · {{ session.device()?.device?.name }}</h1>
      @if (loading()) { <div class="spinner-border"></div> }
      @else if (closed(); as c) {
        <div class="card mb-3" data-test="drawer-closed"><div class="card-body text-center">
          <h2 class="h5">Drawer closed</h2>
          <p class="mb-1">Counted <strong>{{ c.counted_cents | money }}</strong></p>
          @if (c.expected_cents !== null) {
            <p class="mb-1">Expected {{ c.expected_cents | money }}</p>
            <p class="fs-4 fw-bold" [class.text-danger]="(c.over_short_cents ?? 0) < 0" [class.text-success]="(c.over_short_cents ?? 0) > 0">
              {{ (c.over_short_cents ?? 0) === 0 ? 'Balanced' : ((c.over_short_cents ?? 0) > 0 ? 'Over ' : 'Short ') }}@if (c.over_short_cents) { {{ abs(c.over_short_cents) | money }} }</p>
          }
          <button class="btn btn-primary" (click)="closed.set(null)">Done</button>
        </div></div>
      } @else if (!drawer()) {
        <div class="card"><div class="card-body">
          <p>No drawer is open on this till. Count the starting cash (float) and open the drawer.</p>
          <div class="input-group mb-3" style="max-width: 20rem"><span class="input-group-text">Float $</span>
            <input class="form-control form-control-lg" type="number" min="0" step="0.01" [(ngModel)]="float" data-test="drawer-float" aria-label="Opening float"></div>
          <button class="btn btn-lg btn-success" (click)="open()" [disabled]="busy()" data-test="drawer-open"><i class="bi bi-unlock me-1"></i>Open drawer</button>
        </div></div>
      } @else {
        @let d = drawer()!;
        <div class="d-flex gap-3 mb-3 flex-wrap">
          <div class="border rounded p-2 px-3"><div class="small text-secondary">Opened</div>{{ d.opened_at | date: 'h:mm a' }} · {{ d.opened_by_name }}</div>
          <div class="border rounded p-2 px-3"><div class="small text-secondary">Float</div>{{ d.opening_float_cents | money }}</div>
          @if (d.expected_cents !== null) { <div class="border rounded p-2 px-3"><div class="small text-secondary">Expected now</div><strong>{{ d.expected_cents | money }}</strong></div> }
        </div>

        @if (mode() === 'idle') {
          <div class="d-flex gap-2 mb-3 flex-wrap">
            <button class="btn btn-lg btn-outline-success" (click)="startCash('pay_in')" data-test="pay-in"><i class="bi bi-box-arrow-in-down me-1"></i>Pay in</button>
            <button class="btn btn-lg btn-outline-warning" (click)="startCash('pay_out')" data-test="pay-out"><i class="bi bi-box-arrow-up me-1"></i>Pay out</button>
            <button class="btn btn-lg btn-outline-secondary" (click)="startCash('tip_out')"><i class="bi bi-piggy-bank me-1"></i>Cash tip out</button>
            <button class="btn btn-lg btn-danger ms-auto" (click)="startClose()" data-test="drawer-close"><i class="bi bi-lock me-1"></i>Count &amp; close</button>
          </div>
          <h2 class="h6">Drawer activity</h2>
          <table class="table table-sm"><tbody>
            @for (m of activity(); track m.id) { <tr><td class="small">{{ m.created_at | date: 'h:mm a' }}</td><td>{{ label[m.kind] }}</td><td>{{ m.reason }}</td><td class="text-end">{{ m.amount_cents | money }}</td><td class="small text-secondary">{{ m.employee_name }}</td></tr> }
            @empty { <tr><td class="text-secondary">No pay-ins or pay-outs yet.</td></tr> }
          </tbody></table>
          @if (d.expected_cents === null) { <p class="small text-secondary">Blind count: the expected total is shown to managers after the drawer is closed.</p> }
        } @else if (mode() === 'cash') {
          <div class="card"><div class="card-body">
            <h2 class="h5">{{ label[kind] }}</h2>
            <div class="row g-2">
              <div class="col-sm-4"><label class="form-label" for="ca">Amount ($)</label><input id="ca" class="form-control form-control-lg" type="number" min="0.01" step="0.01" [(ngModel)]="amount" data-test="cash-amount"></div>
              <div class="col-sm-8"><label class="form-label" for="cr">Reason</label><input id="cr" class="form-control form-control-lg" [(ngModel)]="reason" maxlength="200" placeholder="e.g. Bought ice, change from bank" data-test="cash-reason"></div>
            </div>
            @if (kind !== 'pay_in') { <p class="small text-secondary mt-2 mb-0">Cash leaving the drawer needs a manager's approval.</p> }
            <div class="mt-3 d-flex gap-2"><button class="btn btn-secondary" (click)="mode.set('idle')">Cancel</button>
              <button class="btn btn-primary" (click)="saveCash()" [disabled]="busy() || !amount || !reason.trim()" data-test="cash-save">Save</button></div>
          </div></div>
        } @else {
          <div class="card"><div class="card-body">
            <h2 class="h5">Count the drawer</h2>
            <p class="small text-secondary">Count every bill and coin, including the float.</p>
            <div class="row g-2">
              @for (dn of denoms; track dn.key) {
                <div class="col-6 col-md-4"><div class="input-group"><span class="input-group-text" style="width: 4.5rem">{{ dn.label }}</span>
                  <input class="form-control" type="number" min="0" step="1" inputmode="numeric" [ngModel]="count()[dn.key] || null" (ngModelChange)="setCount(dn.key, $event)" [attr.data-test]="'count-' + dn.key" [attr.aria-label]="dn.label + ' count'">
                  <span class="input-group-text small" style="width: 5.5rem">{{ (count()[dn.key] || 0) * dn.cents | money }}</span></div></div>
              }
              <div class="col-6 col-md-4"><div class="input-group"><span class="input-group-text" style="width: 4.5rem">Rolls $</span>
                <input class="form-control" type="number" min="0" step="0.01" [ngModel]="rolls()" (ngModelChange)="rolls.set(+$event || 0)" aria-label="Coin rolls in dollars"></div></div>
            </div>
            <div class="fs-4 my-3">Counted: <strong data-test="count-total">{{ counted() | money }}</strong></div>
            <input class="form-control mb-3" [(ngModel)]="notes" maxlength="300" placeholder="Notes (optional)">
            <div class="d-flex gap-2"><button class="btn btn-secondary" (click)="mode.set('idle')">Back</button>
              <button class="btn btn-danger" (click)="close()" [disabled]="busy()" data-test="count-submit">Close drawer</button></div>
          </div></div>
        }
      }
    </div></div>
    @if (approval(); as a) {
      <app-approval-dialog [reason]="label[kind] + ' of $' + amount" [error]="a.error" [busy]="busy()" (approve)="saveCash($event)" (cancel)="approval.set(null)" />
    }`,
})
export class PosDrawer implements OnInit {
  private api = inject(Api).pos;
  private toasts = inject(Toasts);
  session = inject(PosSession);
  label = DRAWER_LABEL;
  denoms = DENOMS;
  abs = Math.abs;
  loading = signal(true);
  busy = signal(false);
  drawer = signal<Drawer | null>(null);
  closed = signal<Drawer | null>(null);
  mode = signal<'idle' | 'cash' | 'count'>('idle');
  approval = signal<{ error: string | null } | null>(null);
  count = signal<Record<string, number>>({});
  rolls = signal(0);
  counted = computed(() => DENOMS.reduce((t, d) => t + (this.count()[d.key] || 0) * d.cents, 0) + toCents(this.rolls()));
  activity = computed(() => (this.drawer()?.movements ?? []).filter((m) => m.kind !== 'cash_sale' && m.kind !== 'cash_refund'));
  float = 200;
  kind: 'pay_in' | 'pay_out' | 'tip_out' = 'pay_in';
  amount: number | null = null;
  reason = '';
  notes = '';

  async ngOnInit() {
    try { this.drawer.set(await this.api.get<Drawer | null>('/pos/drawer')); } catch (e) { this.toasts.error(e); }
    this.loading.set(false);
  }

  async open() {
    this.busy.set(true);
    try { this.drawer.set(await this.api.post<Drawer>('/pos/drawer/open', { opening_float_cents: toCents(this.float) })); this.toasts.success('Drawer open'); }
    catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }

  startCash(kind: 'pay_in' | 'pay_out' | 'tip_out') { this.kind = kind; this.amount = null; this.reason = kind === 'tip_out' ? 'Cash tips paid out' : ''; this.mode.set('cash'); }

  async saveCash(pin?: string) {
    this.busy.set(true);
    try {
      this.drawer.set(await this.api.post<Drawer>('/pos/drawer/cash', { kind: this.kind, amount_cents: toCents(this.amount ?? 0), reason: this.reason.trim(), approval: pin ? { pin } : null }));
      this.approval.set(null); this.mode.set('idle'); this.toasts.success(`${this.label[this.kind]} recorded`);
    } catch (e) {
      if (isApprovalError(e)) this.approval.set({ error: pin ? toApiError(e).message : null });
      else { this.approval.set(null); this.toasts.error(e); }
    } finally { this.busy.set(false); }
  }

  startClose() { this.count.set({}); this.rolls.set(0); this.notes = ''; this.mode.set('count'); }
  setCount(key: string, v: unknown) { this.count.update((c) => ({ ...c, [key]: Math.max(0, Math.floor(Number(v) || 0)) })); }

  async close() {
    if (!confirm(`Close the drawer with ${(this.counted() / 100).toFixed(2)} counted?`)) return;
    const detail: Record<string, number> = { ...this.count() };
    if (this.rolls()) detail['rolls'] = toCents(this.rolls());
    this.busy.set(true);
    try {
      this.closed.set(await this.api.post<Drawer>('/pos/drawer/close', { count_detail: detail, counted_cents: this.counted(), notes: this.notes || null }));
      this.drawer.set(null); this.mode.set('idle');
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }
}
