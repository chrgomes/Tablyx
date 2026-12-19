import { Injectable, computed, inject, signal } from '@angular/core';
import { Api, toApiError } from './api';

export interface PlatformMe { id: string; email: string; name: string; role: 'owner' | 'support' | 'billing'; permissions: string[]; }
export interface PlatformLogin {
  status: 'code_required' | 'setup_required'; challenge_token: string;
  otpauth_uri: string | null; qr_image: string | null; secret: string | null;
}
export interface PlatformSessionOut { access_token: string; expires_at: string; scope: 'platform'; recovery_codes: string[] | null; }

/** Renew this long before the token expires, while the portal is in use. */
const RENEW_BEFORE_MS = 10 * 60_000;
/** Activity within this window counts as "in use". */
const ACTIVE_MS = 5 * 60_000;

/** Tablyx staff session for the platform portal (Phase 8a). Sign-in is a password and then an authenticator-app code.
 *  The token lives only in memory, so a reload or a new tab signs in again, and it is renewed only while someone is
 *  using the portal: after the idle timeout the server refuses it and the portal asks for the password and code. */
@Injectable({ providedIn: 'root' })
export class PlatformSession {
  private api = inject(Api);
  readonly token = signal<string | null>(null);
  readonly me = signal<PlatformMe | null>(null);
  readonly signedIn = computed(() => this.me() !== null);
  private expiresAt = 0;
  private lastActivity = Date.now();
  private timer: ReturnType<typeof setInterval> | null = null;
  private readonly onActivity = () => (this.lastActivity = Date.now());

  can(perm: string): boolean { return this.me()?.permissions.includes(perm) ?? false; }

  login(email: string, password: string) {
    return this.api.anon.post<PlatformLogin>('/platform/auth/login', { email, password });
  }

  /** Second step: `setup` confirms a new authenticator app, `verify` checks a code, `recover` uses a recovery code. */
  async complete(step: 'setup' | 'verify' | 'recover', challenge_token: string, code: string): Promise<string[] | null> {
    const s = await this.api.anon.post<PlatformSessionOut>(`/platform/auth/${step}`, { challenge_token, code: code.trim() });
    this.accept(s);
    this.me.set(await this.api.platform.get<PlatformMe>('/platform/auth/me'));
    this.start();
    return s.recovery_codes;
  }

  private accept(s: PlatformSessionOut) {
    this.token.set(s.access_token);
    this.expiresAt = Date.parse(s.expires_at);
  }

  private start() {
    if (this.timer) return;
    for (const ev of ['pointerdown', 'keydown']) window.addEventListener(ev, this.onActivity, { passive: true });
    this.timer = setInterval(() => void this.tick(), 60_000);
  }

  private async tick() {
    if (!this.token()) return;
    const left = this.expiresAt - Date.now();
    if (left > RENEW_BEFORE_MS || Date.now() - this.lastActivity > ACTIVE_MS) return;
    try { this.accept(await this.api.platform.post<PlatformSessionOut>('/platform/auth/refresh')); }
    catch (e) { console.warn(toApiError(e).message); }
  }

  async logout(): Promise<void> {
    try { await this.api.platform.post('/platform/auth/logout'); } catch (e) { console.warn(toApiError(e).message); }
    this.clear();
  }

  clear(): void {
    this.token.set(null);
    this.me.set(null);
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
    for (const ev of ['pointerdown', 'keydown']) window.removeEventListener(ev, this.onActivity);
  }
}
