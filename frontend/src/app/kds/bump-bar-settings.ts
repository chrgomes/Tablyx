import { DatePipe } from '@angular/common';
import { Component, HostListener, inject, input, output, signal } from '@angular/core';
import { Api, toApiError } from '../core/api';
import { KitchenSettings } from '../core/models';
import { BUMP_ACTIONS, BumpAction, BumpActionInfo, BumpBarKeys, digitOf, keyId, keyLabel } from '../core/bump-bar';
import { Modal } from '../shared/modal';

/** Bump bar / keyboard layout for this kitchen screen: what each key does, and "press a key to assign". */
@Component({
  selector: 'app-bump-bar-settings',
  imports: [Modal, DatePipe],
  template: `
    <app-modal [title]="editable() ? 'Bump bar and keyboard' : 'Keys on this screen'" size="lg" (closed)="closed.emit()">
      @if (editable()) {
        <p class="small text-secondary">Plug a USB bump bar, keypad or keyboard into this screen (Bluetooth keypads work too). To change
          a key, choose <strong>Add key</strong> and press the button on the bump bar.</p>
      }
      <div class="alert py-2 small d-flex align-items-center gap-2" [class]="keys.source() === 'own' ? 'alert-warning' : 'alert-secondary'" data-test="bump-source">
        <i class="bi bi-diagram-3"></i>
        <span class="me-auto">
          @switch (keys.source()) {
            @case ('own') { This screen has <strong>its own layout</strong>. Other kitchen screens are not changed. }
            @case ('shared') { This screen uses the <strong>layout shared by all kitchen screens</strong>
              (set by {{ keys.shared().updatedBy }}, {{ keys.shared().updatedAt | date: 'MMM d, HH:mm' }}). }
            @default { This screen uses the <strong>default layout</strong>, like every kitchen screen here. }
          }
        </span>
        @if (editable() && keys.source() === 'own') {
          <button class="btn btn-sm btn-outline-secondary text-nowrap" (click)="keys.useShared()" data-test="bump-use-shared">
            {{ keys.shared().keys ? 'Use the shared layout' : 'Use the default layout' }}</button>
        }
      </div>
      @if (editable() && keys.source() === 'own') {
        <p class="small text-secondary mb-2">Changes here apply to this screen only, until you share them with
          <strong>Apply to all kitchen screens</strong>.</p>
      }
      <table class="table table-sm align-middle small mb-2" data-test="bump-keys">
        <thead><tr><th>Action</th><th>Keys</th>@if (editable()) { <th></th> }</tr></thead>
        <tbody>
          @for (a of actions; track a.action) {
            <tr [class.table-warning]="listening() === a.action">
              <td>{{ text(a) }}</td>
              <td>
                @for (k of keys.keys()[a.action]; track k) {
                  <span class="badge text-bg-light border me-1 mb-1 fs-6 fw-normal">{{ label(k) }}
                    @if (editable()) { <button class="btn-close ms-1 align-middle" style="font-size:.55rem" (click)="keys.remove(a.action, k)"
                            [attr.aria-label]="'Remove ' + label(k)"></button> }</span>
                } @empty { <span class="text-secondary">none</span> }
              </td>
              @if (editable()) {
                <td class="text-end text-nowrap">
                  @if (listening() === a.action) { <span class="text-warning-emphasis me-2" data-test="bump-listening">Press a key…</span>
                    <button class="btn btn-sm btn-outline-secondary" (click)="listening.set(null)">Cancel</button> }
                  @else { <button class="btn btn-sm btn-outline-primary" (click)="listen(a.action)" [attr.data-test]="'assign-' + a.action">Add key</button> }
                </td>
              }
            </tr>
          }
          <tr><td>Jump to the 1st–9th ticket or order on screen</td><td><span class="badge text-bg-light border fs-6 fw-normal">1</span> …
            <span class="badge text-bg-light border fs-6 fw-normal">9</span> <span class="text-secondary">(top row or keypad)</span></td>@if (editable()) { <td></td> }</tr>
        </tbody>
      </table>
      @if (note()) { <div class="small text-danger" role="alert">{{ note() }}</div> }
      <div footer>
        @if (editable()) {
          <button class="btn btn-outline-secondary" (click)="reset()">Reset to default</button>
          <button class="btn btn-outline-primary me-auto" (click)="applyToAll()" [disabled]="sharing()" data-test="bump-apply-all">
            <i class="bi bi-broadcast me-1"></i>Apply to all kitchen screens</button>
        }
        <button class="btn btn-primary" (click)="closed.emit()">Done</button>
      </div>
    </app-modal>`,
})
export class BumpBarSettings {
  keys = inject(BumpBarKeys);
  editable = input(true);
  /** On the expo screen the keys work on orders; show what each does there and hide what does not apply. */
  expo = input(false);
  /** The takeout screen: orders like expo, plus split-screen lanes. */
  takeout = input(false);
  closed = output<void>();
  get actions() { return BUMP_ACTIONS.filter((a) => this.text(a) !== '—'); }
  text(a: BumpActionInfo) { return this.takeout() ? a.takeout ?? a.expo : this.expo() ? a.expo : a.label; }
  listening = signal<BumpAction | null>(null);
  note = signal('');
  label = keyLabel;
  sharing = signal(false);
  private api = inject(Api).anon;

  /** Make this layout the one every kitchen screen at the location uses (screens with their own
   *  layout switch to it too). */
  async applyToAll() {
    if (!confirm('Use this layout on every kitchen screen at this location? Screens with their own layout switch to it too.')) return;
    this.sharing.set(true);
    try {
      const s = await this.api.put<KitchenSettings>('/kds/keys', { keys: this.keys.keys() });
      this.keys.useShared();
      this.keys.setShared({ keys: s.bump_keys ?? null, updatedAt: s.bump_keys_updated_at ?? null, updatedBy: s.bump_keys_updated_by ?? null });
      this.note.set('');  // the source line above now says the layout is shared; no popup on kitchen screens
    } catch (e) { this.note.set(toApiError(e).message); } finally { this.sharing.set(false); }
  }

  listen(a: BumpAction) { this.note.set(''); this.listening.set(a); }
  reset() { if (confirm('Use the default keys on this screen only?')) this.keys.reset(); }

  /** The ticket screen ignores keys while this dialog is open, so an assigned key does nothing else. */
  @HostListener('window:keydown', ['$event'])
  onKey(e: KeyboardEvent) {
    const action = this.listening();
    if (!action) return;
    const id = keyId(e);
    if (!id) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    if (id === 'Escape') { this.listening.set(null); return; }
    if (digitOf(id) !== null) { this.note.set('Number keys 1–9 are kept for jumping to a ticket. Choose another key.'); return; }
    this.keys.assign(action, id);
    this.listening.set(null);
  }
}
