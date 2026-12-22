import { Injectable, inject } from '@angular/core';
import { Api } from '../core/api';

export type DisplayStage = 'idle' | 'order' | 'paying' | 'done';

/** Tells the server what this POS shows on its customer display (cafés). Deduplicated and best effort: a display
 *  that is not there, or a failed call, never gets in the way of taking the order. */
@Injectable({ providedIn: 'root' })
export class CustomerDisplay {
  private api = inject(Api).pos;
  private last = '';
  private lastStage: DisplayStage = 'idle';
  private lastAt = 0;
  private timer: ReturnType<typeof setTimeout> | undefined;

  show(orderId: string | null, stage: DisplayStage, changeCents = 0, version = '') {
    if (!orderId) stage = 'idle';
    // a new order screen opens right after a sale: keep the "thank you" up for its time
    if (stage === 'idle' && this.lastStage === 'done' && Date.now() - this.lastAt < 30_000) return;
    const key = `${orderId}|${stage}|${changeCents}|${version}`;
    if (key === this.last) return;
    this.last = key;
    clearTimeout(this.timer);
    this.timer = setTimeout(() => {
      this.lastStage = stage;
      this.lastAt = Date.now();
      this.api.put('/pos/display', { order_id: orderId, stage, change_cents: changeCents }).catch(() => undefined);
    }, stage === 'done' ? 0 : 250);
  }

  /** Open the customer display in a second window (for a second monitor on this computer). */
  openWindow() { window.open('/display', 'tablyx-customer-display', 'popup=yes,width=1280,height=800'); }
}
