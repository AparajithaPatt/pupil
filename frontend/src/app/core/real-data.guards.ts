/*
 * When demo mode is off (the hosted app), pages that would otherwise fall back to the hackathon's
 * scripted demo send the student to their own data instead.
 */
import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { catchError, map, of } from 'rxjs';
import { ApiService } from './api.service';
import { APP_CONFIG } from './config';

/** /session with no session chosen in Setup (and no ?id=) → Setup. */
export const sessionChosenGuard: CanActivateFn = (route) => {
  if (APP_CONFIG.demoMode) return true;
  const router = inject(Router);
  const state = router.getCurrentNavigation()?.extras?.state as { subjectId?: string } | undefined;
  if (state?.subjectId || route.queryParamMap.get('id')) return true;
  return router.createUrlTree(['/setup']);
};

/** /map with no session → the latest session's map, or Setup if there are none yet. */
export const latestMapGuard: CanActivateFn = (route) => {
  if (APP_CONFIG.demoMode) return true;
  const router = inject(Router);
  const state = router.getCurrentNavigation()?.extras?.state as { sessionId?: string } | undefined;
  if (state?.sessionId || route.queryParamMap.get('session')) return true;
  return inject(ApiService)
    .listSessions()
    .pipe(
      map((sessions) => {
        const latest = sessions.find((s) => s.endedAt) || sessions[0];
        return latest ? router.createUrlTree(['/map'], { queryParams: { session: latest.id } }) : router.createUrlTree(['/setup']);
      }),
      catchError(() => of(router.createUrlTree(['/']))),
    );
};
