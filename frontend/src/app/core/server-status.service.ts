/*
 * SERVER WAKE-UP
 * --------------
 * On a free host the backend goes to sleep after 15 minutes without visitors and takes about a
 * minute to start again. This pings /api/health when the app opens and keeps trying for a while,
 * so the app can show "waking up" instead of a confusing error.
 */
import { HttpClient } from '@angular/common/http';
import { Injectable, inject, signal } from '@angular/core';
import { catchError, map, of, timeout } from 'rxjs';
import { API_BASE } from './api.service';

export type ServerState = 'checking' | 'up' | 'waking' | 'down';

const RETRY_EVERY_MS = 4000;
const GIVE_UP_AFTER_MS = 120_000;

@Injectable({ providedIn: 'root' })
export class ServerStatus {
  private http = inject(HttpClient);
  readonly state = signal<ServerState>('checking');
  private startedAt = 0;
  private timer?: ReturnType<typeof setTimeout>;

  /** Start checking (safe to call more than once). */
  check(): void {
    clearTimeout(this.timer);
    this.startedAt = Date.now();
    this.ping();
  }

  private ping(): void {
    this.http
      .get(`${API_BASE}/api/health`)
      .pipe(
        timeout(10_000),
        map(() => true),
        catchError(() => of(false)),
      )
      .subscribe((ok) => {
        if (ok) {
          this.state.set('up');
          return;
        }
        if (Date.now() - this.startedAt > GIVE_UP_AFTER_MS) {
          this.state.set('down');
          return;
        }
        this.state.set('waking');
        this.timer = setTimeout(() => this.ping(), RETRY_EVERY_MS);
      });
  }
}
