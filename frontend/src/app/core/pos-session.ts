import { Injectable, computed, inject, signal } from '@angular/core';
import { Api, ApiError } from './api';
import { detectCapabilities } from './device-info';
import { CurrentDevice, Me, TokenOut } from './models';

/** Terminal session. The device credential is an HttpOnly cookie; the staff PIN session token is
 *  kept in memory only, so a reload or idle timeout returns the terminal to the PIN pad. */
@Injectable({ providedIn: 'root' })
export class PosSession {
  private api = inject(Api);
  readonly device = signal<CurrentDevice | null>(null);
  readonly deviceChecked = signal(false);
  readonly token = signal<string | null>(null);
  readonly me = signal<Me | null>(null);
  readonly unlocked = computed(() => this.me() !== null);
  private idleTimer: ReturnType<typeof setTimeout> | null = null;
  readonly idleMinutes = 5;

  /** How this terminal's location works (quick service). */
  readonly service = computed(() => this.device()?.location ?? null);
  readonly counter = computed(() => !!this.service()?.counter_mode);
  readonly showFloor = computed(() => this.service()?.show_floor !== false);
  /** This tablet sells cash orders when there is no internet (quick service part 3). */
  readonly offlineTablet = computed(() => !!this.device()?.device.offline_enabled && !!this.service()?.offline_cash && !!this.service()?.counter_mode);
  /** Where the POS opens: the floor plan, or a new counter order. */
  homeUrl(): string { return this.showFloor() ? '/pos/floor' : '/pos/new?channel=takeout'; }

  has(perm: string): boolean { return this.me()?.permissions.includes(perm) ?? false; }

  async checkDevice(): Promise<CurrentDevice | null> {
    try {
      const d = await this.api.anon.get<CurrentDevice>('/devices/current');
      this.device.set(d);
      localStorage.setItem('pos.device', JSON.stringify(d));
      this.api.anon.post('/devices/current/heartbeat', detectCapabilities()).catch(() => undefined);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) { this.device.set(null); localStorage.removeItem('pos.device'); }
      else if (!this.device() && this.cachedDevice()) this.device.set(this.cachedDevice());  // offline: as last seen
      else throw e;
    } finally {
      this.deviceChecked.set(true);
    }
    return this.device();
  }

  private cachedDevice(): CurrentDevice | null {
    try { return JSON.parse(localStorage.getItem('pos.device') ?? 'null'); } catch { return null; }
  }

  async pinLogin(pin: string): Promise<void> {
    const t = await this.api.anon.post<TokenOut>('/auth/pin-login', { pin });
    this.token.set(t.access_token);
    this.me.set(await this.api.pos.get<Me>('/auth/me'));
    this.touch();
  }

  /** Reset the idle auto-lock timer (called on user interaction). */
  touch(): void {
    if (!this.me()) return;
    if (this.idleTimer) clearTimeout(this.idleTimer);
    this.idleTimer = setTimeout(() => this.lock(), this.idleMinutes * 60_000);
  }

  lock(): void {
    if (this.idleTimer) clearTimeout(this.idleTimer);
    this.token.set(null);
    this.me.set(null);
  }
}
