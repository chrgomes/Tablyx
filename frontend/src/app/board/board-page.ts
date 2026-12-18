import { Component, DestroyRef, OnInit, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Api, toApiError } from '../core/api';
import { LiveEvents } from '../core/live-events';
import { Board } from '../core/models';

/** Customer-facing pickup board ("Now ready"). Read-only; runs on a screen registered as a
 *  "Pickup board" device. Shows order numbers (and first names if the location turns that on). */
@Component({
  selector: 'app-board',
  imports: [RouterLink],
  template: `
    @if (state() === 'ready' && board(); as b) {
      <div class="board vh-100 d-flex flex-column">
        <header class="text-center py-3 border-bottom border-secondary">
          <div class="h2 mb-0 fw-semibold">{{ b.location_name }}</div>
        </header>
        <div class="flex-grow-1 d-flex min-h-0">
          <section class="col-5 p-4 border-end border-secondary overflow-hidden">
            <h2 class="h3 text-secondary text-uppercase mb-4"><i class="bi bi-hourglass-split me-2"></i>Preparing</h2>
            <div class="nums prep" data-test="preparing">
              @for (e of b.preparing; track e.order_number) {
                <div class="num">{{ e.order_number }}@if (e.name) { <span class="name">{{ e.name }}</span> }</div>
              }
            </div>
          </section>
          <section class="col-7 p-4 overflow-hidden">
            <h2 class="h3 text-success text-uppercase mb-4"><i class="bi bi-bell-fill me-2"></i>Ready for pickup</h2>
            <div class="nums ready" data-test="ready">
              @for (e of b.ready; track e.order_number) {
                <div class="num" [class.new]="isNew(e.ready_at)">{{ e.order_number }}@if (e.name) { <span class="name">{{ e.name }}</span> }</div>
              } @empty { <div class="text-secondary fs-3">—</div> }
            </div>
          </section>
        </div>
      </div>
    } @else if (state() === 'loading') {
      <div class="vh-100 d-flex align-items-center justify-content-center bg-black"><span class="spinner-border text-light"></span></div>
    } @else {
      <div class="vh-100 d-flex align-items-center justify-content-center bg-dark text-light p-3 text-center">
        <div style="max-width: 480px">
          <i class="bi bi-tv display-4 text-secondary"></i>
          <h1 class="h4 mt-2">{{ state() === 'offline' ? 'Cannot reach the server' : 'This screen is not a registered pickup board' }}</h1>
          @if (state() !== 'offline') {
            <p class="text-secondary">Register it in the back office under <strong>Devices → Register this device</strong> as a <strong>Pickup board</strong>.</p>
            <a class="btn btn-outline-light" routerLink="/admin/devices">Back office</a>
          }
        </div>
      </div>
    }`,
  styles: `
    :host { display: block; cursor: none; }
    .board { background: #000; color: #fff; }
    .min-h-0 { min-height: 0; }
    .nums { display: flex; flex-wrap: wrap; gap: 1rem 2rem; align-content: flex-start; }
    .num { font-weight: 800; line-height: 1; display: flex; flex-direction: column; align-items: center; }
    .prep .num { font-size: clamp(2rem, 5vw, 4.5rem); color: #adb5bd; }
    .ready .num { font-size: clamp(3rem, 8vw, 7.5rem); color: #20c997; }
    .num .name { font-size: 1.4rem; font-weight: 500; color: #ddd; margin-top: .25rem; }
    .num.new { animation: pop 1.2s ease-in-out 4; }
    @keyframes pop { 50% { transform: scale(1.12); color: #fff; } }
  `,
})
export class BoardPage implements OnInit {
  private api = inject(Api).anon;
  private live = inject(LiveEvents);
  private destroyRef = inject(DestroyRef);
  state = signal<'loading' | 'ready' | 'unregistered' | 'offline'>('loading');
  board = signal<Board | null>(null);
  private skew = 0;

  ngOnInit() {
    this.load();
    // Order status changes (ready / picked up) arrive as "orders"; also poll so old entries drop off.
    this.live.on('orders', () => this.load(), this.destroyRef, 20_000);
    this.live.on('kitchen', () => this.load(), this.destroyRef, 60_000);
  }

  async load() {
    try {
      const b = await this.api.get<Board>('/board');
      this.skew = new Date(b.server_time).getTime() - Date.now();
      this.board.set(b);
      this.state.set('ready');
    } catch (e) {
      const err = toApiError(e);
      if (err.status === 401 || err.status === 403) this.state.set('unregistered');
      else if (this.state() !== 'ready') this.state.set('offline');
    }
  }

  isNew(readyAt: string | null) {
    return !!readyAt && Date.now() + this.skew - new Date(readyAt).getTime() < 60_000;
  }
}
