import { ChangeDetectionStrategy, Component, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { filter, merge } from 'rxjs';
import { NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { APP_CONFIG } from '../../core/config';
import { Brand } from '../brand/brand';
import { Icon } from '../icon/icon';

/** Dark sidebar + page area, shared by Home, Setup and the Understanding Map. */
@Component({
  selector: 'app-layout',
  imports: [RouterOutlet, RouterLink, RouterLinkActive, Brand, Icon],
  templateUrl: './app-layout.html',
  styleUrl: './app-layout.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class AppLayout {
  protected readonly auth = inject(AuthService);
  private readonly router = inject(Router);
  private readonly api = inject(ApiService);

  protected readonly nav = [
    { to: '/', label: 'Home', icon: 'home', exact: true },
    { to: '/setup', label: 'Teach', icon: 'book', exact: false },
    { to: '/map', label: 'Understanding maps', icon: 'map', exact: false },
    { to: '/ask', label: 'Ask Pupil', icon: 'bulb', exact: false },
    { to: '/courses', label: 'Courses', icon: 'link', exact: false },
    ...(APP_CONFIG.demoMode ? [{ to: '/session', label: 'Past sessions', icon: 'clock', exact: false }] : []),
  ];

  /** Text for the "Canvas connected" card, from the backend. */
  protected readonly syncStatus = signal<{ ok: boolean; text: string }>({ ok: true, text: 'Checking Canvas…' });

  constructor() {
    this.refreshStatus();
    // connecting Canvas or loading a course changes this, so re-check after every page change
    merge(this.router.events.pipe(filter((e) => e instanceof NavigationEnd)), this.api.canvasChanged)
      .pipe(takeUntilDestroyed(inject(DestroyRef)))
      .subscribe(() => this.refreshStatus());
  }

  private refreshStatus(): void {
    this.api.canvasStatus().subscribe({
      next: (s) => {
        const loaded = s.courses.filter((c) => c.materials > 0).length;
        const loading = s.courses.some((c) => c.load.status === 'queued' || c.load.status === 'running');
        this.syncStatus.set(
          !s.connected
            ? { ok: false, text: 'Connect Canvas to load your courses' }
            : {
                ok: true,
                text: loading
                  ? 'Loading a course…'
                  : `${loaded} course${loaded === 1 ? '' : 's'} ready to teach`,
              },
        );
      },
      error: () =>
        this.syncStatus.set({ ok: false, text: APP_CONFIG.demoMode ? 'Backend not running' : 'Server unavailable' }),
    });
  }

  protected logout(): void {
    this.auth.logout();
    this.router.navigate(['/login'], { replaceUrl: true });
  }
}
