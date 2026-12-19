import { Component, ElementRef, OnDestroy, effect, input, viewChild } from '@angular/core';
import { RouterLink } from '@angular/router';
import type { Chart, ChartConfiguration } from 'chart.js';
import { CellUnit, Figure, KpiCard, ReportTable, cellText, kpiText } from '../core/analytics';

/** One KPI tile: value, change against the comparison, a good/bad indicator, the formula on hover and a link to the records. */
@Component({
  selector: 'app-kpi-card',
  imports: [RouterLink],
  template: `
    @let k = card();
    <div class="card h-100 kpi" [attr.data-kpi]="k.key">
      <div class="card-body py-2 px-3">
        <div class="d-flex align-items-start">
          <div class="small text-secondary me-auto">{{ k.label }}</div>
          <i class="bi bi-info-circle text-secondary small ms-1" [title]="k.explanation" tabindex="0" [attr.aria-label]="k.explanation"></i>
        </div>
        <div class="fs-4 fw-semibold lh-sm my-1" [class.text-secondary]="!k.available">{{ text(k.value) }}</div>
        @if (k.tracked && k.value !== null && k.previous !== null) {
          <div class="small" [class.text-success]="k.status === 'good'" [class.text-danger]="k.status === 'bad'" [class.text-secondary]="k.status === 'neutral' || !k.status">
            @if (k.trend === 'up') { <i class="bi bi-arrow-up-right"></i> } @else if (k.trend === 'down') { <i class="bi bi-arrow-down-right"></i> } @else { <i class="bi bi-arrow-right"></i> }
            {{ k.change_percent === null ? 'new' : (k.change_percent > 0 ? '+' : '') + k.change_percent + '%' }}
            <span class="text-secondary">vs {{ text(k.previous) }}</span>
          </div>
        }
        @if (k.target !== null) {
          <div class="small" data-target [class.text-success]="k.target_status === 'met'" [class.text-danger]="k.target_status === 'missed'" [class.text-secondary]="!k.target_status">
            @if (k.target_status === 'met') { <i class="bi bi-check-circle me-1"></i> } @else if (k.target_status === 'missed') { <i class="bi bi-x-circle me-1"></i> }
            Target {{ text(k.target) }}{{ k.target_status ? ' · ' + k.target_status : '' }}
          </div>
        } @else { <div class="small text-secondary">No target</div> }
        @if (k.note) { <div class="small text-warning-emphasis mt-1"><i class="bi bi-exclamation-triangle me-1"></i>{{ k.note }}</div> }
        @else if (k.completeness_percent !== null && k.completeness_percent < 100) { <div class="small text-secondary mt-1">{{ k.completeness_percent }}% of data present</div> }
        @if (k.drill) { <a class="small" [routerLink]="k.drill">View records</a> }
      </div>
    </div>`,
  styles: `.kpi { min-height: 128px; }`,
})
export class KpiCardView {
  card = input.required<KpiCard>();
  text = (v: number | null) => kpiText(v, this.card().unit);
}

/** A Chart.js canvas. Chart.js is imported on first use, so it only loads on pages that draw a chart. */
@Component({
  selector: 'app-chart',
  template: `<div class="position-relative" [style.height.px]="height()"><canvas #c [attr.aria-label]="label()" role="img"></canvas></div>`,
})
export class ChartView implements OnDestroy {
  config = input.required<ChartConfiguration>();
  height = input(260);
  label = input('Chart');
  private canvas = viewChild.required<ElementRef<HTMLCanvasElement>>('c');
  private chart: Chart | null = null;

  constructor() {
    effect(() => { void this.draw(this.config()); });
  }

  private async draw(cfg: ChartConfiguration) {
    const { Chart, registerables } = await import('chart.js');
    Chart.register(...registerables);
    if (this.chart) { this.chart.destroy(); this.chart = null; }
    this.chart = new Chart(this.canvas().nativeElement, {
      ...cfg, options: { responsive: true, maintainAspectRatio: false, animation: false, ...(cfg.options ?? {}) },
    } as ChartConfiguration);
  }

  ngOnDestroy() { this.chart?.destroy(); }
}

/** Shared chart colours: the current period, the comparison, and a categorical set for shares. */
export const SERIES = { current: '#0d6efd', compare: '#adb5bd' };
export const PALETTE = ['#0d6efd', '#20c997', '#fd7e14', '#6f42c1', '#d63384', '#198754', '#6c757d'];
export const moneyTick = (v: number | string) => `$${(Number(v) / 100).toLocaleString('en-CA', { maximumFractionDigits: 0 })}`;

/** Summary figures and self-describing tables of an operations report (7b); the same spec feeds the exports. */
@Component({
  selector: 'app-report-tables',
  template: `
    @if (summary().length) {
      <div class="row g-2 mb-3">
        @for (f of summary(); track f.key) {
          <div class="col-6 col-md-4 col-xl-3 col-xxl-2">
            <div class="card h-100" [attr.data-figure]="f.key"><div class="card-body py-2 px-3">
              <div class="small text-secondary">{{ f.label }}</div>
              <div class="fs-5 fw-semibold">{{ cell(f.value, f.unit) || '—' }}</div>
              @if (f.note) { <div class="small text-secondary">{{ f.note }}</div> }
            </div></div>
          </div>
        }
      </div>
    }
    @for (t of tables(); track t.key) {
      <div class="card mb-3" [attr.data-table]="t.key">
        <div class="card-header py-2 d-flex"><strong class="me-auto">{{ t.title }}</strong><span class="small text-secondary">{{ t.rows.length }} rows</span></div>
        @if (t.rows.length) {
          <div class="table-responsive" style="max-height: 480px"><table class="table table-sm table-hover mb-0 small">
            <thead class="sticky-top"><tr>@for (c of t.columns; track c.key) { <th [class.text-end]="c.unit !== 'text'">{{ c.label }}</th> }</tr></thead>
            <tbody>@for (r of t.rows; track $index) {
              <tr>@for (c of t.columns; track c.key) {
                <td [class.text-end]="c.unit !== 'text'" [class.text-nowrap]="c.unit === 'date'" [class]="tone(c.key, r[c.key])">{{ cell(r[c.key], c.unit) }}</td>
              }</tr>
            }</tbody>
          </table></div>
        } @else { <div class="card-body small text-secondary">Nothing in this period.</div> }
        @if (t.note) { <div class="card-footer small text-secondary">{{ t.note }}</div> }
      </div>
    }`,
})
export class ReportTablesView {
  summary = input<Figure[]>([]);
  tables = input<ReportTable[]>([]);
  cell = (v: string | number | null | undefined, unit: CellUnit) => cellText(v, unit);
  /** Quadrant badges and signed variances. */
  tone(key: string, v: string | number | null | undefined): string {
    if (key === 'quadrant') return { Star: 'text-success fw-semibold', Plowhorse: 'text-primary', Puzzle: 'text-warning-emphasis', Dog: 'text-danger' }[v as string] ?? '';
    if ((key === 'variance_hours' || key === 'late' || key === 'late_starts' || key === 'missed_shifts') && typeof v === 'number' && v > 0) return 'text-danger';
    return '';
  }
}

export const QUADRANT_COLOURS: Record<string, string> = { Star: '#198754', Plowhorse: '#0d6efd', Puzzle: '#fd7e14', Dog: '#dc3545' };
