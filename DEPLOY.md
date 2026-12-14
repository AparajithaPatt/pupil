# Deploying Pupil (free tiers)

This puts Pupil online so real students can sign up, connect their own Canvas account, load their courses and teach the AI students. Everything runs on free plans. It takes about 30 minutes the first time.

| Part | Runs on | What it does | Free plan limits that matter |
| ---- | ------- | ------------ | ---------------------------- |
| Frontend (Angular) | **Vercel** | The website students open | Plenty for a student project |
| Backend (FastAPI) | **Render** | Login, Canvas, course loading, the AI student | 512 MB memory; sleeps after 15 min idle and takes about a minute to wake |
| Database (Postgres + pgvector) | **Supabase** | Accounts, course text, knowledge graph, sessions | 500 MB; pauses after a week with no activity (the keep-alive job below prevents this) |
| AI model | **Groq** | Pip, Sage and Milo's replies and grading | A daily request and token limit per model |

You'll need: a GitHub account with access to this repo, and about 30 minutes. No credit card is needed for any of the four.

> **Who should do this:** Render and Vercel need permission to read the GitHub repo. The easiest way is for the repo owner to do steps 3 and 4, or to add the person deploying as a repo admin.

---

## 1. Database: Supabase

1. Sign up at [supabase.com](https://supabase.com) and click **New project**.
2. Name it `pupil`, **generate a strong database password and save it somewhere safe**, and choose the region **Southeast Asia (Singapore)**. Render will run in Singapore too, so the two are close together, which keeps the app fast.
3. Wait for the project to start (a minute or two).
4. Click **Connect** at the top of the project page, choose **Session pooler**, and copy the connection string. It looks like:

   ```
   postgresql://postgres.abcdefghijkl:[YOUR-PASSWORD]@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres
   ```

5. Replace `[YOUR-PASSWORD]` with your database password. Keep this full string for step 3.

**Use the Session pooler string, not "Direct connection".** The direct connection only works over IPv6, which Render can't reach.
**If your password has symbols** like `@`, `#`, `/` or `%`, they break the connection string. The simplest fix is to reset the database password (Project Settings → Database) to one with only letters and numbers.

You don't need to create any tables. The backend creates them itself the first time it starts.

## 2. AI model: Groq

1. Sign up at [console.groq.com](https://console.groq.com).
2. Go to **API Keys** → **Create API Key**, name it `pupil`, and copy the key (it starts with `gsk_`). Keep it for step 3.
3. **Turn on zero data retention:** go to **Settings → Data Controls** and switch on **Zero Data Retention**. Students' explanations go to Groq, and this stops Groq keeping them. Groq doesn't train on API data either way.

The backend is already set up to use Groq's `openai/gpt-oss-120b`, falling back to `qwen/qwen3.6-27b` and then `openai/gpt-oss-20b` when one model hits its free daily limit. Groq retires models from time to time; if replies stop working, check [Groq's deprecations page](https://console.groq.com/docs/deprecations) and update `LLM_MODEL` on Render.

## 3. Backend: Render

1. Sign up at [render.com](https://render.com) with your GitHub account.
2. Click **New → Blueprint**, connect GitHub if asked, and pick this repository. Render reads `render.yaml` from the repo.
3. Render asks for three values:

   | Variable | What to paste |
   | -------- | ------------- |
   | `DATABASE_URL` | The Supabase connection string from step 1 |
   | `OPENAI_API_KEY` | Your Groq key from step 2 |
   | `CORS_ORIGINS` | For now, `http://localhost:4200`. You'll change it to your Vercel address in step 5. |

   `JWT_SECRET` and `FERNET_KEY` are generated for you, and the rest are already filled in.
4. Click **Apply**. The first build takes about 5–10 minutes (it installs everything and downloads the embedding model into the image).
5. When it says **Live**, copy your service's address from the top of the page, e.g. `https://pupil-api.onrender.com`.
6. Check it: open `https://pupil-api.onrender.com/api/health?deep=1` in your browser. You should see `{"ok":true,"database":"ok"}`.
7. **Save a copy of `FERNET_KEY`** (Environment tab → reveal → copy it into your password manager). It encrypts every student's Canvas token. If it's ever lost or changed, everyone has to reconnect Canvas.

## 4. Frontend: Vercel

1. Sign up at [vercel.com](https://vercel.com) with your GitHub account.
2. Click **Add New → Project** and import this repository.
3. Set **Root Directory** to `frontend`. Leave the build settings as they are: `frontend/vercel.json` sets them.
4. Under **Environment Variables**, add:

   | Name | Value |
   | ---- | ----- |
   | `PUPIL_API_URL` | Your Render address from step 3, e.g. `https://pupil-api.onrender.com` (no slash at the end) |

5. Click **Deploy**. When it finishes, copy your site's address, e.g. `https://pupil.vercel.app`.

## 5. Let the frontend talk to the backend

Browsers block a website from calling a server unless the server allows it.

1. In Render, open your service → **Environment**.
2. Change `CORS_ORIGINS` to your Vercel address, exactly as it appears in the browser, with no slash at the end, e.g. `https://pupil.vercel.app`. To allow more than one address, separate them with commas.
3. Save. Render redeploys automatically (a couple of minutes).

Optional: Vercel also creates a preview address for every pull request. To let those work too, add `CORS_ORIGIN_REGEX` with a value like `https://pupil-.*\.vercel\.app`.

## 6. Keep the database awake

A free Supabase project pauses after a week without database activity, for example over the holidays. The repo has a GitHub Action that pings the backend twice a week to prevent this.

1. In GitHub, open the repo → **Settings → Secrets and variables → Actions → Variables** tab → **New repository variable**.
2. Name: `PUPIL_API_URL`. Value: your Render address.
3. To test it, go to the **Actions** tab → **Keep the free database awake** → **Run workflow**.

## 7. Try it

1. Open your Vercel address. The first visit can show **"Waking up the Pupil server"** for up to a minute. That's the free Render plan starting up.
2. Click **Create an account** and sign up.
3. You land on **Your courses**. Follow the three steps to create a Canvas access token (Canvas → Account → Settings → **+ New access token**), paste it, and click **Connect Canvas**.
4. Click **Load this course** on a course. It reads the slides and notebooks from Canvas, which takes a minute or two for a typical course. You can leave the page while it runs.
5. Click **Teach this course** and teach Pip something.

---

## Before you invite other students

Pupil stores real student data, so check these first:

- **University rules.** Students paste a Canvas access token, which gives Pupil access to their Canvas account. Check RMIT's IT acceptable-use rules on third-party apps and access tokens. If you want to grow beyond friends testing it, talk to RMIT about a proper Canvas Developer Key (OAuth), which is the approved way for apps to connect.
- **Where data goes.** Accounts, course text and sessions are stored in Supabase (Singapore). Students' explanations are sent to Groq (US) to generate replies. Make sure the sign-up page tells students this. It already says what Pupil stores, and that they can delete it.
- **Course material.** Each student's loaded slides are only visible to that student. Don't add any feature that shares one student's loaded material with another, because the slides are the university's copyright.
- **Deleting data.** Students can delete their account and all of its data from the Courses page. Removing a course's material is also on that page.

## Troubleshooting

| What you see | What to do |
| ------------ | ---------- |
| "Waking up the Pupil server" never goes away | Open your Render dashboard. If the service failed, read its **Logs**. The most common cause is a wrong `DATABASE_URL`: check you used the Session pooler string and the right password. |
| The site loads but nothing works, and the browser console mentions **CORS** | `CORS_ORIGINS` on Render must match your Vercel address exactly: `https://`, no slash at the end. |
| Vercel build fails with "PUPIL_API_URL is not set" | Add the variable in Vercel → Project → Settings → Environment Variables, then **Redeploy**. |
| "Canvas didn't accept that token" | The token was copied incompletely, has expired, or was deleted in Canvas. Create a new one. |
| A course load says **Failed** or **Interrupted** | Click **Try again**. Files that were already read are skipped, so it carries on where it stopped. Interrupted usually means Render restarted (e.g. after a deploy). |
| Pip's replies become short and repetitive | The free Groq quota for the day is used up, so the app has fallen back to its rule-based replies. It resets daily. Check usage in the Groq console. |
| `/api/health?deep=1` says database unavailable | The Supabase project may be paused. Open it in the Supabase dashboard and click **Restore**. |
| Render logs say the service ran out of memory | Rare, because the image is tuned for 512 MB. If it keeps happening with big courses, upgrade the service to **Starter** (below). |

## When you outgrow the free plans

| Upgrade | Cost (check current prices) | What it fixes |
| ------- | --------------------------- | ------------- |
| Render **Starter** instance | About US$7/month | No more sleeping, so no one-minute wake-up. Five times the CPU, so courses load faster. |
| Groq **Developer** tier | Pay per use; the `gpt-oss` models are cheap per million tokens | Much higher daily limits |
| Supabase **Pro** | About US$25/month | 8 GB database, backups, never pauses |

With a bigger server you can also switch on `TRANSCRIBE_RECORDINGS=true` (lecture recordings uploaded to Canvas get transcribed) and `GRAPH_USE_LLM=true` (better key ideas, but it uses more AI quota).

## Running the hosted setup locally

To check a change before deploying, you can run the same setup on your machine:

```
# a local Postgres with pgvector, e.g. with Docker
docker run -d --name pupil-db -e POSTGRES_PASSWORD=pupil -p 5432:5432 pgvector/pgvector:pg16

# backend tests against it
cd backend
TEST_DATABASE_URL=postgresql://postgres:pupil@localhost:5432/postgres .venv/bin/python -m pytest -q

# a fake Canvas with a sample course (token: demo-token-pupil-123)
.venv/bin/python -m devtools.fake_canvas
```

Then run the backend with `DATABASE_URL=postgresql://postgres:pupil@localhost:5432/postgres`, `CANVAS_BASE_URL=http://localhost:9000` and `APP_ENV=production` (plus `JWT_SECRET` and `FERNET_KEY`), and set `demoMode: false` in `frontend/public/config.js`.
