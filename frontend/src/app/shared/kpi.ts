import { Component, ElementRef, OnDestroy, effect, input, viewChild } from '@angular/core';
import { RouterLink } from '@angular/router';
import type { Chart, ChartConfiguration } from 'chart.js';
import { KpiCard, kpiText } from '../core/analytics';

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
        <div class="small text-secondary">Target —</div>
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
