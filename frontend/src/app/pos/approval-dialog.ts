import { Component, input, output } from '@angular/core';
import { Modal } from '../shared/modal';
import { PinPad } from '../shared/pin-pad';

@Component({
  selector: 'app-approval-dialog',
  imports: [Modal, PinPad],
  template: `
    <app-modal title="Manager approval" size="sm" (closed)="cancel.emit()">
      <p class="text-center mb-1">{{ reason() }}</p>
      <p class="text-center small text-secondary">A manager enters their PIN to approve.</p>
      @if (error()) { <div class="alert alert-danger py-1 small text-center">{{ error() }}</div> }
      <app-pin-pad [busy]="busy()" [error]="!!error()" (entered)="approve.emit($event)" />
      <div footer><button class="btn btn-secondary" (click)="cancel.emit()">Cancel</button></div>
    </app-modal>`,
})
export class ApprovalDialog {
  reason = input('');
  error = input<string | null>(null);
  busy = input(false);
  approve = output<string>();
  cancel = output<void>();
}
