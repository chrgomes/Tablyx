import { Component, Injectable, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { toApiError } from '../core/api';

export interface Toast { id: number; kind: 'success' | 'danger' | 'info' | 'warning'; text: string; link?: { text: string; url: string }; }

/** Errors that a higher plan would lift: the toast links to the plan page. */
const PLAN_CODES = ['plan_limit', 'feature_not_in_plan'];

@Injectable({ providedIn: 'root' })
export class Toasts {
  readonly items = signal<Toast[]>([]);
  private seq = 0;

  show(text: string, kind: Toast['kind'] = 'info', ms = 3500, link?: Toast['link']): void {
    const t = { id: ++this.seq, kind, text, link };
    this.items.update((xs) => [...xs, t]);
    setTimeout(() => this.dismiss(t.id), ms);
  }
  success(text: string) { this.show(text, 'success'); }
  error(e: unknown) {
    const err = toApiError(e);
    if (PLAN_CODES.includes(err.code)) this.show(err.message, 'warning', 9000, { text: 'See plans', url: '/admin/plan' });
    else this.show(err.message, 'danger', 6000);
  }
  dismiss(id: number) { this.items.update((xs) => xs.filter((x) => x.id !== id)); }
}

@Component({
  selector: 'app-toasts',
  imports: [RouterLink],
  template: `
    <div class="toast-container position-fixed bottom-0 end-0 p-3" style="z-index: 1100">
      @for (t of toasts.items(); track t.id) {
        <div class="toast show align-items-center border-0" [class]="'text-bg-' + t.kind" role="alert" aria-live="assertive">
          <div class="d-flex">
            <div class="toast-body">{{ t.text }}
              @if (t.link) { <a class="ms-1 fw-semibold link-dark" [routerLink]="t.link.url" (click)="toasts.dismiss(t.id)">{{ t.link.text }}</a> }</div>
            <button type="button" class="btn-close btn-close-white me-2 m-auto" aria-label="Close" (click)="toasts.dismiss(t.id)"></button>
          </div>
        </div>
      }
    </div>`,
})
export class ToastHost { toasts = inject(Toasts); }
