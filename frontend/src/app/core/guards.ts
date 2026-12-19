import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { AdminSession } from './admin-session';

export const adminGuard: CanActivateFn = async (_route, state) => {
  const session = inject(AdminSession);
  const router = inject(Router);
  if (await session.restore()) return true;
  return router.createUrlTree(['/admin/login'], { queryParams: { next: state.url } });
};

export const guestGuard: CanActivateFn = async () => {
  const session = inject(AdminSession);
  const router = inject(Router);  // inject() only works before the first await
  return (await session.restore()) ? router.createUrlTree(['/admin']) : true;
};
