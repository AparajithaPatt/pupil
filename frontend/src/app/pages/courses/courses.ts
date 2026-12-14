import { ChangeDetectionStrategy, Component, OnDestroy, computed, inject, signal } from '@angular/core';
import { NgTemplateOutlet } from '@angular/common';
import { Router, RouterLink } from '@angular/router';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { CanvasCourse, CanvasStatus, CourseLoad, SessionState } from '../../core/models';
import { Icon } from '../../shared/icon/icon';

const ACTIVE = new Set(['queued', 'running']);
const POLL_MS = 2000;

/**
 * "Your courses": connect Canvas with an access token, then load each course's slides and notebooks.
 * Loading runs on the server in the background; this page polls its progress.
 */
@Component({
  selector: 'app-courses',
  imports: [RouterLink, NgTemplateOutlet, Icon],
  templateUrl: './courses.html',
  styleUrl: './courses.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Courses implements OnDestroy {
  private readonly api = inject(ApiService);
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);

  protected readonly status = signal<CanvasStatus | null>(null);
  protected readonly loadError = signal('');

  // ---- connecting
  protected readonly token = signal('');
  protected readonly showToken = signal(false);
  protected readonly connecting = signal(false);
  protected readonly connectError = signal('');
  protected readonly justConnected = signal<string | null>(null);

  // ---- courses
  protected readonly showOlder = signal(false);
  protected readonly courseError = signal<Record<string, string>>({});
  protected readonly confirmRemove = signal<string | null>(null);

  // ---- your data
  protected readonly deleteOpen = signal(false);
  protected readonly deletePassword = signal('');
  protected readonly deleting = signal(false);
  protected readonly deleteError = signal('');

  protected readonly canvasUrl = computed(() => this.status()?.server.canvas_url || 'https://rmit.instructure.com');
  protected readonly settingsUrl = computed(() => `${this.canvasUrl()}/profile/settings`);

  /** Courses that are loaded, loading, or still running this term come first; finished ones are folded away. */
  protected readonly current = computed(() => (this.status()?.courses || []).filter((c) => !this.isOld(c)));
  protected readonly older = computed(() => (this.status()?.courses || []).filter((c) => this.isOld(c)));
  protected readonly anyLoaded = computed(() => (this.status()?.courses || []).some((c) => c.materials > 0));

  private pollers = new Map<string, ReturnType<typeof setTimeout>>();

  constructor() {
    this.refresh();
  }

  ngOnDestroy(): void {
    this.pollers.forEach((t) => clearTimeout(t));
  }

  protected refresh(): void {
    this.loadError.set('');
    this.api.canvasStatus().subscribe({
      next: (s) => this.apply(s),
      error: (e: Error) => this.loadError.set(e.message),
    });
  }

  private apply(s: CanvasStatus): void {
    this.status.set(s);
    for (const c of s.courses) if (ACTIVE.has(c.load.status)) this.poll(c.course_id);
  }

  // ---------------------------------------------------------------- connect
  protected connect(event: Event): void {
    event.preventDefault();
    const token = this.token().trim();
    if (token.length < 10) {
      this.connectError.set('Paste the whole access token from Canvas. It is a long string of letters and numbers.');
      return;
    }
    this.connecting.set(true);
    this.connectError.set('');
    this.api.connectCanvas(token).subscribe({
      next: (s) => {
        this.connecting.set(false);
        this.token.set('');
        this.justConnected.set(s.canvas_name || 'your account');
        this.apply(s);
        this.auth.refreshProfile();
      },
      error: (e: Error) => {
        this.connecting.set(false);
        this.connectError.set(e.message);
      },
    });
  }

  protected disconnect(): void {
    this.api.disconnectCanvas().subscribe({ next: () => this.refresh() });
  }

  // ---------------------------------------------------------------- loading courses
  protected load(c: CanvasCourse): void {
    this.setCourseError(c.course_id, '');
    this.patch(c.course_id, { course_id: c.course_id, status: 'queued', stage: 'Starting', message: null });
    this.api.loadCourse(c.course_id).subscribe({
      next: (l) => {
        this.patch(c.course_id, l);
        this.poll(c.course_id);
      },
      error: (e: Error) => {
        this.patch(c.course_id, c.load);
        this.setCourseError(c.course_id, e.message);
      },
    });
  }

  private poll(courseId: string): void {
    if (this.pollers.has(courseId)) return;
    const tick = () => {
      this.api.courseLoadStatus(courseId).subscribe({
        next: (l) => {
          this.patch(courseId, l);
          if (ACTIVE.has(l.status)) {
            this.pollers.set(courseId, setTimeout(tick, POLL_MS));
          } else {
            this.pollers.delete(courseId);
            this.api.invalidate();
            this.refresh(); // pick up the new material count
          }
        },
        // the server may be waking up or restarting: keep trying, a little slower
        error: () => this.pollers.set(courseId, setTimeout(tick, POLL_MS * 3)),
      });
    };
    this.pollers.set(courseId, setTimeout(tick, POLL_MS));
  }

  protected remove(c: CanvasCourse): void {
    this.confirmRemove.set(null);
    this.api.removeCourseContent(c.course_id).subscribe({
      next: () => this.refresh(),
      error: (e: Error) => this.setCourseError(c.course_id, e.message),
    });
  }

  protected teachState(c: CanvasCourse): SessionState {
    return { subjectId: c.course_id, mode: 'single' };
  }

  // ---------------------------------------------------------------- your data
  protected deleteAccount(event: Event): void {
    event.preventDefault();
    if (!this.deletePassword()) {
      this.deleteError.set('Enter your password to confirm.');
      return;
    }
    this.deleting.set(true);
    this.deleteError.set('');
    this.api.deleteAccount(this.deletePassword()).subscribe({
      next: () => {
        this.auth.logout();
        this.router.navigate(['/login'], { replaceUrl: true, state: { deleted: true } });
      },
      error: (e: Error) => {
        this.deleting.set(false);
        this.deleteError.set(e.message);
      },
    });
  }

  // ---------------------------------------------------------------- view helpers
  protected isActive(c: CanvasCourse): boolean {
    return ACTIVE.has(c.load.status);
  }

  protected percent(l: CourseLoad): number {
    if (!l.files_total) return l.status === 'completed' ? 100 : 8;
    return Math.max(8, Math.round((100 * (l.files_done || 0)) / l.files_total));
  }

  protected summaryLine(c: CanvasCourse): string {
    const s = c.load.summary || {};
    const parts: string[] = [];
    if (c.materials) parts.push(`${c.materials} file${c.materials === 1 ? '' : 's'} ready to teach`);
    if (s.concepts) parts.push(`${s.concepts} key ideas found`);
    if (s.recordings_skipped) parts.push(`${s.recordings_skipped} recording${s.recordings_skipped === 1 ? '' : 's'} skipped`);
    if (s.locked) parts.push(`${s.locked} locked on Canvas`);
    if (s.failed?.length) parts.push(`${s.failed.length} couldn't be read`);
    return parts.join(' · ');
  }

  protected term(c: CanvasCourse): string {
    const d = c.start_at ? new Date(c.start_at) : null;
    return d && !isNaN(+d) ? d.toLocaleDateString(undefined, { month: 'short', year: 'numeric' }) : '';
  }

  protected value(event: Event): string {
    return (event.target as HTMLInputElement).value;
  }

  private isOld(c: CanvasCourse): boolean {
    if (c.materials > 0 || ACTIVE.has(c.load.status)) return false;
    const end = c.end_at ? new Date(c.end_at) : null;
    return !!end && !isNaN(+end) && end.getTime() < Date.now() - 30 * 86_400_000;
  }

  private patch(courseId: string, load: CourseLoad): void {
    const s = this.status();
    if (!s) return;
    this.status.set({ ...s, courses: s.courses.map((c) => (c.course_id === courseId ? { ...c, load } : c)) });
  }

  private setCourseError(courseId: string, msg: string): void {
    this.courseError.update((m) => ({ ...m, [courseId]: msg }));
  }
}
