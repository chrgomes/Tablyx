import { Component, Injectable, inject, signal } from '@angular/core';
import { toApiError } from '../core/api';

export interface Toast { id: number; kind: 'success' | 'danger' | 'info' | 'warning'; text: string; }

@Injectable({ providedIn: 'root' })
export class Toasts {
  readonly items = signal<Toast[]>([]);
  private seq = 0;

  show(text: string, kind: Toast['kind'] = 'info', ms = 3500): void {
    const t = { id: ++this.seq, kind, text };
    this.items.update((xs) => [...xs, t]);
    setTimeout(() => this.dismiss(t.id), ms);
  }
  success(text: string) { this.show(text, 'success'); }
  error(e: unknown) { this.show(toApiError(e).message, 'danger', 6000); }
  dismiss(id: number) { this.items.update((xs) => xs.filter((x) => x.id !== id)); }
}

@Component({
  selector: 'app-toasts',
  template: `
    <div class="toast-container position-fixed top-0 start-50 translate-middle-x p-2" style="z-index: 1100">
      @for (t of toasts.items(); track t.id) {
        <div class="toast show align-items-center border-0" [class]="'text-bg-' + t.kind" role="alert" aria-live="assertive">
          <div class="d-flex">
            <div class="toast-body">{{ t.text }}</div>
            <button type="button" class="btn-close btn-close-white me-2 m-auto" aria-label="Close" (click)="toasts.dismiss(t.id)"></button>
          </div>
        </div>
      }
    </div>`,
})
export class ToastHost { toasts = inject(Toasts); }
