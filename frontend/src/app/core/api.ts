import { HttpClient, HttpContext, HttpContextToken, HttpErrorResponse, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { firstValueFrom } from 'rxjs';
import { ApiErrorBody, Scope } from './models';

export const API_BASE = '/api/v1';
/** Which session's bearer token the interceptor attaches. */
export const SCOPE = new HttpContextToken<Scope | null>(() => null);

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details: unknown = null) { super(message); }
}

export function toApiError(e: unknown): ApiError {
  if (e instanceof ApiError) return e;
  if (e instanceof HttpErrorResponse) {
    const body = e.error as Partial<ApiErrorBody> | null;
    if (body?.error) return new ApiError(e.status, body.error.code, body.error.message, body.error.details);
    if (e.status === 0) return new ApiError(0, 'network', 'Cannot reach the server. Check the connection.');
    return new ApiError(e.status, 'http_error', e.statusText || 'Request failed');
  }
  return new ApiError(0, 'unknown', e instanceof Error ? e.message : 'Unexpected error');
}

type Params = Record<string, string | number | boolean | string[] | null | undefined>;

/** Promise-based JSON client bound to one session scope. */
export class ScopedApi {
  constructor(private http: HttpClient, private scope: Scope | null) {}

  private opts(params?: Params) {
    let p = new HttpParams();
    for (const [k, v] of Object.entries(params ?? {})) {
      if (v === null || v === undefined || v === '') continue;
      if (Array.isArray(v)) v.forEach((x) => (p = p.append(k, x)));
      else p = p.set(k, String(v));
    }
    return { params: p, withCredentials: true, context: new HttpContext().set(SCOPE, this.scope) };
  }

  private async run<T>(obs: Promise<T>): Promise<T> {
    try { return await obs; } catch (e) { throw toApiError(e); }
  }

  get<T>(path: string, params?: Params) { return this.run(firstValueFrom(this.http.get<T>(API_BASE + path, this.opts(params)))); }
  post<T>(path: string, body: unknown = {}) { return this.run(firstValueFrom(this.http.post<T>(API_BASE + path, body, this.opts()))); }
  put<T>(path: string, body: unknown) { return this.run(firstValueFrom(this.http.put<T>(API_BASE + path, body, this.opts()))); }
  patch<T>(path: string, body: unknown) { return this.run(firstValueFrom(this.http.patch<T>(API_BASE + path, body, this.opts()))); }
  delete<T>(path: string) { return this.run(firstValueFrom(this.http.delete<T>(API_BASE + path, this.opts()))); }
  /** A file (PDF...) fetched with this session's credentials. */
  blob(path: string, params?: Params) { return this.run(firstValueFrom(this.http.get(API_BASE + path, { ...this.opts(params), responseType: 'blob' }))); }
}

/** Open a fetched file in a new tab (falls back to a download when pop-ups are blocked). */
export function openBlob(b: Blob, name: string) {
  const url = URL.createObjectURL(b);
  const w = window.open(url, '_blank');
  if (!w) { const a = document.createElement('a'); a.href = url; a.download = name; a.click(); }
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

/** Save a fetched file (CSV, spreadsheet...) under the given name. */
export function saveBlob(b: Blob, name: string) {
  const url = URL.createObjectURL(b);
  const a = document.createElement('a'); a.href = url; a.download = name; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

@Injectable({ providedIn: 'root' })
export class Api {
  private http = inject(HttpClient);
  readonly admin = new ScopedApi(this.http, 'admin');
  readonly pos = new ScopedApi(this.http, 'pos');
  readonly platform = new ScopedApi(this.http, 'platform');
  readonly anon = new ScopedApi(this.http, null);
}
