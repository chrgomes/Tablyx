import { Component, input, output } from '@angular/core';

/** Lightweight Bootstrap-styled modal driven by Angular (no Bootstrap JS). */
@Component({
  selector: 'app-modal',
  template: `
    <div class="modal d-block" tabindex="-1" role="dialog" aria-modal="true" (keydown.escape)="closed.emit()">
      <div class="modal-dialog modal-dialog-scrollable modal-dialog-centered" [class]="sizeClass()">
        <div class="modal-content">
          <div class="modal-header">
            <h5 class="modal-title">{{ title() }}</h5>
            <button type="button" class="btn-close" aria-label="Close" (click)="closed.emit()"></button>
          </div>
          <div class="modal-body"><ng-content /></div>
          <div class="modal-footer"><ng-content select="[footer]" /></div>
        </div>
      </div>
    </div>
    <div class="modal-backdrop show" (click)="closed.emit()"></div>`,
})
export class Modal {
  title = input('');
  size = input<'sm' | 'lg' | 'xl' | ''>('');
  closed = output<void>();
  sizeClass = () => (this.size() ? `modal-${this.size()}` : '');
}
