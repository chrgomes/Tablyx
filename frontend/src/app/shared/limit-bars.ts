import { Component, input } from '@angular/core';

export interface LimitUse { kind: string; label: string; used: number; allowed: number | null; }

/** Plan usage bars (locations, devices, staff): used against allowed, orange at the limit, red over it. */
@Component({
  selector: 'app-limit-bars',
  styles: `.limit-label::first-letter { text-transform: uppercase; } .limit-label { display: inline-block; }`,
  template: `
    @for (l of limits(); track l.kind) {
      <div class="mb-3" [attr.data-limit]="l.kind">
        <div class="d-flex small mb-1">
          <span class="limit-label me-auto">{{ l.label }}</span>
          <span [class.text-danger]="over(l)" [class.fw-semibold]="atOrOver(l)">{{ l.used }} of {{ l.allowed ?? 'unlimited' }}</span>
        </div>
        <div class="progress" style="height: 8px" role="progressbar" [attr.aria-label]="l.label" [attr.aria-valuenow]="l.used"
             aria-valuemin="0" [attr.aria-valuemax]="l.allowed">
          <div class="progress-bar" [style.width.%]="width(l)" [style.background-color]="colour(l)"></div>
        </div>
        @if (over(l)) { <div class="small text-danger mt-1">Over the limit: everything keeps working, but no more can be added.</div> }
        @else if (atOrOver(l)) { <div class="small text-secondary mt-1">At the limit: no more can be added.</div> }
      </div>
    }`,
})
export class LimitBars {
  limits = input.required<LimitUse[]>();
  atOrOver(l: LimitUse) { return l.allowed !== null && l.used >= l.allowed; }
  over(l: LimitUse) { return l.allowed !== null && l.used > l.allowed; }
  width(l: LimitUse) { return l.allowed === null ? (l.used ? 8 : 0) : Math.min(100, l.allowed ? (l.used / l.allowed) * 100 : 100); }
  colour(l: LimitUse) { return this.over(l) ? 'var(--bs-danger)' : this.atOrOver(l) ? 'var(--tx-orange)' : 'var(--tx-navy-2)'; }
}
