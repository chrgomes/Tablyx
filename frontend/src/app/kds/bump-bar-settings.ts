import { Component, HostListener, inject, input, output, signal } from '@angular/core';
import { BUMP_ACTIONS, BumpAction, BumpBarKeys, digitOf, keyId, keyLabel } from '../core/bump-bar';
import { Modal } from '../shared/modal';

/** Bump bar / keyboard layout for this kitchen screen: what each key does, and "press a key to assign". */
@Component({
  selector: 'app-bump-bar-settings',
  imports: [Modal],
  template: `
    <app-modal [title]="editable() ? 'Bump bar and keyboard' : 'Keys on this screen'" size="lg" (closed)="closed.emit()">
      @if (editable()) {
        <p class="small text-secondary">Plug a USB bump bar, keypad or keyboard into this screen (Bluetooth keypads work too). To change
          a key, choose <strong>Add key</strong> and press the button on the bump bar. These settings are kept on this screen only.</p>
      }
      <table class="table table-sm align-middle small mb-2" data-test="bump-keys">
        <thead><tr><th>Action</th><th>Keys</th>@if (editable()) { <th></th> }</tr></thead>
        <tbody>
          @for (a of actions; track a.action) {
            <tr [class.table-warning]="listening() === a.action">
              <td>{{ a.label }}@if (a.expo !== '—' && a.expo !== a.label) { <div class="text-secondary">Expo: {{ a.expo }}</div> }</td>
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
        @if (editable()) { <button class="btn btn-outline-secondary me-auto" (click)="reset()">Reset to default</button> }
        <button class="btn btn-primary" (click)="closed.emit()">Done</button>
      </div>
    </app-modal>`,
})
export class BumpBarSettings {
  keys = inject(BumpBarKeys);
  editable = input(true);
  closed = output<void>();
  actions = BUMP_ACTIONS;
  listening = signal<BumpAction | null>(null);
  note = signal('');
  label = keyLabel;

  listen(a: BumpAction) { this.note.set(''); this.listening.set(a); }
  reset() { if (confirm('Go back to the default keys on this screen?')) this.keys.reset(); }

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
