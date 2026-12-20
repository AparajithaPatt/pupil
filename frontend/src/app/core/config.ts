/*
 * RUNTIME CONFIG
 * --------------
 * Read from public/config.js, which loads before the app. Locally that file points at
 * http://localhost:8000 with demo mode on. On Vercel, scripts/write-config.mjs rewrites it at build
 * time from the PUPIL_API_URL environment variable, so the same code runs in both places.
 *
 *   apiBase   where the FastAPI backend lives
 *   demoMode  true: show the hackathon's sample data and scripted demo when there's no real data,
 *             and offer "Continue with Canvas" demo sign-in. Must be false for real students.
 */
export interface AppConfig {
  apiBase: string;
  demoMode: boolean;
}

const fromPage = (window as unknown as { __PUPIL_CONFIG__?: Partial<AppConfig> }).__PUPIL_CONFIG__ || {};

export const APP_CONFIG: AppConfig = {
  apiBase: (fromPage.apiBase || 'http://localhost:8000').replace(/\/+$/, ''),
  demoMode: fromPage.demoMode ?? true,
};
