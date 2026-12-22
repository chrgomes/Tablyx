import { DestroyRef, Injectable, NgZone, inject } from '@angular/core';
import { API_BASE } from './api';

export type LiveTopic = 'kitchen' | 'orders' | 'print' | 'config' | 'assist' | 'catering' | 'display';

/** Server-Sent Events from /events for this terminal's location (authenticated by the device cookie).
 *  Events say only "something changed"; pages re-read what they show. Each subscriber also gets a
 *  slow polling tick so a lost stream never leaves a screen stale. */
@Injectable({ providedIn: 'root' })
export class LiveEvents {
  private source: EventSource | null = null;
  private listeners = new Map<LiveTopic, Set<() => void>>();
  private zone = inject(NgZone);
  connected = false;

  /** Call `fn` on each change of `topic` (and every `pollMs` as a fallback) until `destroyRef` is destroyed. */
  on(topic: LiveTopic, fn: () => void, destroyRef: DestroyRef, pollMs = 30_000): void {
    const set = this.listeners.get(topic) ?? new Set();
    set.add(fn);
    this.listeners.set(topic, set);
    this.open();
    const timer = setInterval(fn, pollMs);
    destroyRef.onDestroy(() => {
      clearInterval(timer);
      set.delete(fn);
      if ([...this.listeners.values()].every((s) => s.size === 0)) this.close();
    });
  }

  private open() {
    if (this.source || typeof EventSource === 'undefined') return;
    const es = new EventSource(`${API_BASE}/events`, { withCredentials: true });
    this.source = es;
    es.addEventListener('hello', () => (this.connected = true));
    es.onerror = () => (this.connected = false);
    for (const topic of ['kitchen', 'orders', 'print', 'config', 'assist', 'display'] as LiveTopic[]) {
      es.addEventListener(topic, () => this.zone.run(() => this.listeners.get(topic)?.forEach((fn) => fn())));
    }
  }

  private close() {
    this.source?.close();
    this.source = null;
    this.connected = false;
  }
}
