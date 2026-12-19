import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { AdminSession } from './admin-session';
import { PlatformSession } from './platform-session';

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

/** Pages of a feature outside the tenant's plan send the user to the plan page. */
export const featureGuard = (feature: string): CanActivateFn => () => {
  const session = inject(AdminSession);
  return session.hasFeature(feature) ? true : inject(Router).createUrlTree(['/admin/plan'], { queryParams: { feature } });
};

export const platformGuard: CanActivateFn = (_route, state) => {
  const session = inject(PlatformSession);
  return session.signedIn() ? true : inject(Router).createUrlTree(['/platform/login'], { queryParams: { next: state.url } });
};
