import { HttpClient } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { firstValueFrom } from 'rxjs';
import { API_BASE, Api, toApiError } from './api';
import { Me, TokenOut } from './models';

/** Back-office session (email + password). The access token lives only in memory; the refresh
 *  token is an HttpOnly cookie the browser sends to /api/v1/auth only. */
@Injectable({ providedIn: 'root' })
export class AdminSession {
  private api = inject(Api);
  private http = inject(HttpClient);
  readonly token = signal<string | null>(null);
  readonly me = signal<Me | null>(null);
  readonly signedIn = computed(() => this.me() !== null);
  private restoring: Promise<boolean> | null = null;
  private refreshing: Promise<string | null> | null = null;

  has(perm: string): boolean { return this.me()?.permissions.includes(perm) ?? false; }
  hasFeature(feature: string): boolean { return this.me()?.features?.includes(feature) ?? false; }
  allLocations(): boolean { return this.me()?.all_locations ?? false; }

  async login(email: string, password: string): Promise<void> {
    const t = await this.api.anon.post<TokenOut>('/auth/login', { email, password });
    await this.accept(t);
  }

  async register(body: unknown): Promise<void> {
    const t = await this.api.anon.post<TokenOut>('/auth/register', body);
    await this.accept(t);
  }

  private async accept(t: TokenOut): Promise<void> {
    this.token.set(t.access_token);
    this.me.set(await this.api.admin.get<Me>('/auth/me'));
  }

  /** Called by guards on first navigation: silently restores a session from the refresh cookie. */
  restore(): Promise<boolean> {
    if (this.me()) return Promise.resolve(true);
    this.restoring ??= (async () => {
      const tok = await this.refresh();
      if (!tok) return false;
      try { this.me.set(await this.api.admin.get<Me>('/auth/me')); return true; } catch { return false; }
    })().finally(() => (this.restoring = null));
    return this.restoring;
  }

  /** Single-flight refresh; used by the interceptor when the access token expires. */
  refresh(): Promise<string | null> {
    this.refreshing ??= firstValueFrom(this.http.post<TokenOut>(`${API_BASE}/auth/refresh`, {}, { withCredentials: true }))
      .then((t) => { this.token.set(t.access_token); return t.access_token; })
      .catch(() => { this.clear(); return null; })
      .finally(() => (this.refreshing = null));
    return this.refreshing;
  }

  async logout(): Promise<void> {
    try { await this.api.anon.post('/auth/logout'); } catch (e) { console.warn(toApiError(e).message); }
    this.clear();
  }

  clear(): void { this.token.set(null); this.me.set(null); }
}
