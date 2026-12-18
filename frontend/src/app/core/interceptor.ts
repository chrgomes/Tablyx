import { HttpErrorResponse, HttpInterceptorFn, HttpRequest } from '@angular/common/http';
import { inject } from '@angular/core';
import { Router } from '@angular/router';
import { catchError, from, switchMap, throwError } from 'rxjs';
import { SCOPE } from './api';
import { AdminSession } from './admin-session';
import { PosSession } from './pos-session';

const withToken = (req: HttpRequest<unknown>, token: string | null) =>
  token ? req.clone({ setHeaders: { Authorization: `Bearer ${token}` } }) : req;

export const authInterceptor: HttpInterceptorFn = (req, next) => {
  const scope = req.context.get(SCOPE);
  if (!scope) return next(req);
  const admin = inject(AdminSession);
  const pos = inject(PosSession);
  const router = inject(Router);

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
