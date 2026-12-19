import { HttpErrorResponse, HttpInterceptorFn, HttpRequest } from '@angular/common/http';
import { inject } from '@angular/core';
import { Router } from '@angular/router';
import { catchError, from, switchMap, throwError } from 'rxjs';
import { SCOPE } from './api';
import { AdminSession } from './admin-session';
import { PlatformSession } from './platform-session';
import { PosSession } from './pos-session';

const withToken = (req: HttpRequest<unknown>, token: string | null) =>
  token ? req.clone({ setHeaders: { Authorization: `Bearer ${token}` } }) : req;

export const authInterceptor: HttpInterceptorFn = (req, next) => {
  const scope = req.context.get(SCOPE);
  if (!scope) return next(req);
  const admin = inject(AdminSession);
  const pos = inject(PosSession);
  const router = inject(Router);

  if (scope === 'platform') {
    // platform tokens are never refreshed after they expire: an idle portal asks for the password and code again
    const platform = inject(PlatformSession);
    return next(withToken(req, platform.token())).pipe(catchError((e: unknown) => {
      // a wrong current password (account page) is a 401 too, but the session is still good
      if (e instanceof HttpErrorResponse && e.status === 401 && e.error?.error?.code !== 'invalid_credentials') {
        platform.clear();
        router.navigateByUrl('/platform/login');
      }
      return throwError(() => e);
    }));
  }

  if (scope === 'pos') {
    return next(withToken(req, pos.token())).pipe(catchError((e: unknown) => {
      if (e instanceof HttpErrorResponse && e.status === 401) {
        pos.lock();
        if (e.error?.error?.code === 'device_revoked') pos.device.set(null);
        router.navigateByUrl('/pos');
      }
      return throwError(() => e);
    }));
  }

  return next(withToken(req, admin.token())).pipe(catchError((e: unknown) => {
    if (e instanceof HttpErrorResponse && e.status === 401 && e.error?.error?.code === 'token_expired') {
      return from(admin.refresh()).pipe(switchMap((tok) => {
        if (!tok) { router.navigateByUrl('/admin/login'); return throwError(() => e); }
        return next(withToken(req, tok));
      }));
    }
    if (e instanceof HttpErrorResponse && e.status === 401) {
      admin.clear();
      router.navigateByUrl('/admin/login');
    }
    return throwError(() => e);
  }));
};
