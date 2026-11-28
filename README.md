<div align="center">

# Job Application Automation

**Finds internships and fresher jobs, fills in applications with the right resume,<br>
and tracks every reply, all on your Mac.**

![macOS](https://img.shields.io/badge/runs_on-macOS-000000?logo=apple&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-Vite-61DAFB?logo=react&logoColor=black)
![Gemini](https://img.shields.io/badge/Gemini-free_tier-8E75B2?logo=googlegemini&logoColor=white)
![Safe auto-submit](https://img.shields.io/badge/auto--submit-no--login%20sites%20only-F5A623)

[Run it](#run-it) · [Dashboard](#dashboard) · [How it works](#how-it-works) · [Inbox tracking](#inbox-tracking) · [Setup](#setup) · [Files](#files)

<img src="docs/overview.png" alt="The dashboard overview: stat tiles, applied per day chart and pipeline" width="900">

<sub>Screenshot from demo mode (<code>./run.sh --demo</code>), so the companies and numbers are made up.</sub>

</div>

---

<a id="run-it"></a>

## Run it

```bash
./run.sh            # your real tracker
./run.sh --demo     # made-up demo data, to see what the dashboard looks like
```

The dashboard opens by itself at **<http://localhost:8000>**. Needs `uv` and Node, both already installed.

> [!IMPORTANT]
> **Keep one Terminal window open:** the one titled **"Job Applications (keep open)"** (or wherever you ran
> `./run.sh`). That window *is* the app: minimize it, but closing it stops the app. Any other Terminal tabs are safe
> to close. Closed it by accident? Run `./run.sh` again, or log out and in if autostart is on.

## The ground rules

| | |
|---|---|
| **Submits only the safe ones** | With `settings.submitting: safe`, the app submits on Greenhouse, Lever and Ashby (no account, so nothing to get banned) only when every answer came from your profile or saved answers, and only counts it once the site confirms. Forms with AI-written answers, a CAPTCHA, an error or a missing answer stay open in Chrome for you. The Chrome extension (job boards, logged-in sites) never submits. `never` turns auto-submit off. |
| **Private stays private** | Fields under `private:` in `profile.yaml` (email, phone, address, date of birth, marks, diversity answers…) are typed into forms locally and stripped from anything sent to the AI. The *Profile* page shows exactly what the AI sees. |
| **Gmail is read-only** | Nothing is ever marked read, moved, labelled or deleted, and no email content goes to the AI. |
| **Ask once, reuse forever** | A question you haven't answered before pauses that application and shows up under *Questions*. Answer it once and every paused application continues. |

<a id="dashboard"></a>

## Reading the dashboard

| Tile | What it means |
|---|---|
| **Not sent yet** | Jobs lined up for you that haven't gone to the company yet. |
| **Needs you** | Applications waiting on you: a new question, a site to apply on yourself, or a filled form to check and submit. |
| **Applied** | Actually sent to companies, by you or found in your inbox. Includes ones that got a reply. |
| **Response rate** | Of the ones you applied to, how many heard back. |
| **Applications** page | Everything, both applied and lined up. Filter by status to split them. |

**Status flow:**

```mermaid
flowchart LR
    A[Lined up] --> B{Needs you?}
    B -- new question --> C[Needs your answer]
    B -- site it can't fill --> D[Apply yourself]
    B -- filled in Chrome --> E[Ready to submit]
    C --> A
    D --> F
    E -- you press Submit --> F[Waiting to hear back]
    F --> G[Interview]
    F --> H[Rejected]
    G --> I[Offer]
    G --> H
```

<details>
<summary><b>See the Applications page</b></summary>
<br>
<img src="docs/applications.png" alt="The Applications page: status filters and a table of companies, roles, sources and match scores" width="900">
</details>

<a id="how-it-works"></a>

## How it works

```mermaid
flowchart LR
    S["Find<br/><sub>career sites + job boards</sub>"] --> M["Match<br/><sub>filters + Gemini score</sub>"]
    M --> Q["Line up<br/><sub>best matches queued</sub>"]
    Q --> F["Fill<br/><sub>app's Chrome or extension</sub>"]
    F --> U["You submit"]
    U --> T["Track<br/><sub>Gmail, read-only</sub>"]
    T --> D["Dashboard"]
```

| Stage | What happens |
|---|---|
| **Find** | Every 6 hours: company career sites (Greenhouse, Lever, Ashby, SmartRecruiters, Workday) from `data/companies.yaml`, plus LinkedIn, Internshala, Unstop and Wellfound through their **public pages, never logged in**. Requests are few and paced, and a site that pushes back is skipped until next time. Naukri blocks this, so it isn't searched. |
| **Match** | Rule filters (level, role type, location, pay, visa), then Gemini picks the role family and scores the match. Without a key it falls back to keyword matching. |
| **Fill** | **Greenhouse, Lever, Ashby:** press *Fill forms now* and the app's own Chrome window (`data/browser-profile`) opens one tab per job. It uploads the resume first, then fills every field from your answer bank → profile rules → Gemini (open-ended questions only). Each form gets a screenshot and an answer log. **Job boards, Workday, SmartRecruiters:** use the Chrome extension in your own Chrome, so the app never drives your logged-in accounts. |
| **Submit** | You check each tab and press Submit. While the window is open, the app marks an application as applied when the site confirms it. |
| **Track** | Every 30 minutes the app reads Gmail and moves applications forward. Statuses never move backwards. See [Inbox tracking](#inbox-tracking). |
| **Notify** | Mac notifications for new jobs, forms ready, interviews, assessments, offers and rejections. Emails to yourself for interviews, assessments and offers only. |

> [!WARNING]
> **Job boards and their terms.** LinkedIn and some other boards don't allow automated access, even to public pages.
> This project keeps it minimal (public pages only, never logged in, few paced requests, never submits on job boards), but you are
> responsible for how you use it. Turn a board off in `profile.yaml` if you'd rather not search it.

<a id="inbox-tracking"></a>

## Inbox tracking

Job emails are sorted by rules on your Mac into **confirmation → assessment / interview → offer or rejection**, and
the matching application moves forward.

**Applied somewhere else?** (a company site, a referral, before you used the app) There's nothing to link by hand.
When an email doesn't match an application in the tracker, the app **adds that application from the email**. It also
does this when the email is older than the application the app has at that company.

| From the email | Example |
|---|---|
| Company, from the sender name (Workday and other ATS senders handled) | *Visa People Team &lt;visa@myworkday.com&gt;* → **Visa** |
| Role, from the subject or body | *"…for the Agentic AI Engineer role…"* → **Agentic AI Engineer** |
| Neither said? | Role shows as *Role not named in the email* |

These show up with the source **From your inbox** and are marked *added from this email*. Press **Not mine** to
remove one.

| Also automatic | |
|---|---|
| **Duplicates** | The same email from the same sender within 3 weeks is hidden and doesn't notify you twice. |
| **Dismissed senders** | Once you press *Not about my applications*, later emails of that kind from that sender are dismissed too. |
| **Honest counts** | Inbox totals leave out dismissed and duplicate emails. |

> [!NOTE]
> Only emails that don't say which company they're from (for example, a recruiter writing from a personal Gmail) wait
> on the **Inbox** page under *Couldn't tell which company*, for you to link or dismiss.

## Resumes

All 8 resumes are **generated** from `data/profile.yaml`. The facts are written once, and its `resume:` section says
which lines go on which role-family resume. Edit that file, never the PDFs.

```bash
./resume.sh            # rebuild all 8 PDFs (about 2 s) and score them
./resume.sh watch      # rebuild + re-score every time you save profile.yaml
./resume.sh refresh    # download current job descriptions for the keyword stats
./resume.sh check ai_ml_engineer --jd job.txt   # score one resume against one posting
```

<details>
<summary><b>What makes them ATS-friendly</b></summary>
<br>

- One column, real text, standard headings, embedded Arial, no ligatures, icons or tables.
- Shrunk automatically (10.5 → 9.5 pt, then tighter spacing) to fit one page.
- The checker reads every PDF back with two different text extractors and scores:
  - **Parsing:** should always be 100.
  - **Keywords:** how many of the skills that jobs in that family ask for are on the resume, learned from real job
    descriptions. It lists missing keywords you already have elsewhere in your profile (add them) separately from
    ones you don't (only add once true).
- Latest scores: `resumes/ATS-report.md`.

</details>

## Running on its own

| | |
|---|---|
| **Stays awake** | `./run.sh` keeps the Mac awake while the app runs (the screen still turns off). With the lid closed it sleeps anyway unless it's on the charger with an external display, so leave the lid open. |
| **Overnight filling** | At `settings.overnight_fill_at` (default `"05:00"`, `"off"` to stop), queued company-site forms are filled and left open for you to check and submit in the morning. Runs once a day, only up to 3 hours after that time, and only if something is queued. With the lid closed it waits until you open it (still within those 3 hours), and if Chrome freezes for 15 minutes the app closes it and leaves the rest lined up. |
| **Start at login** | `./autostart.sh on` opens a Terminal window at login that runs the app. macOS doesn't let background programs read the Desktop, so it goes through Terminal; allow Terminal's Desktop prompt once. `./autostart.sh off` undoes it, and `./autostart.sh status` checks it. |

<a id="setup"></a>

## One-time setup

<details>
<summary><b>Gmail</b> (for inbox tracking and email notifications)</summary>
<br>

1. Turn on 2-Step Verification for your Google account (Google Account → Security).
2. Create an app password at <https://myaccount.google.com/apppasswords> and name it "Job Applications".
3. Paste it into `.env` after `GMAIL_APP_PASSWORD=` (and set `GMAIL_ADDRESS`), then restart `./run.sh`.

You can revoke the password any time on the same page. Check frequency: `settings.gmail_check_minutes` in
`profile.yaml`. Optional: import `data/gmail-filters.xml` to label job emails (the steps are inside the file).

</details>

<details>
<summary><b>Chrome extension</b> (for job boards, Workday and SmartRecruiters)</summary>
<br>

1. In Chrome, open `chrome://extensions` and switch on **Developer mode**.
2. **Load unpacked** → choose the `extension/` folder in this project. Pin it.
3. Keep the app running. On a job's application page, click the extension → **Fill this page**.

| The extension… | |
|---|---|
| fills only empty fields | keeps anything the site pre-filled from your profile |
| uploads the right resume | matched to the job's role family |
| colour-codes answers | Purple: AI-written · Yellow: needs you |
| handles multi-step forms | press Next on the site, then *Fill* again |
| learns | after you submit, click **I submitted it** to save new answers |
| moves through your queue | **Open next job**, within the daily limits in `settings.daily_limits` |

</details>

<a id="files"></a>

## Where things live

| Path | What it is |
|---|---|
| `data/profile.yaml` | **The knowledge base.** Everything the app says about you comes from here. |
| `data/tracker.db` | Your applications, their history and the question/answer bank (SQLite). |
| `data/companies.yaml` | Company career sites the job finder checks. Add or pause companies here. |
| `resumes/` | One generated PDF per role family, plus `ATS-report.md`. |
| `certificates/` | Certificate files (for filling in years). |
| `.env` | Gemini API key, Gmail app password and free-tier safety caps. Never committed. |
| `data/gmail-filters.xml` | Optional Gmail filters that label job emails. |
| `backups/` | Copies made before big changes to your tracker. Safe to delete once things look right. |
| `INTAKE.md`, `ABOUT_ME.md` | Where the knowledge base came from (reference only; the app doesn't read them). |
| `docs/` | Screenshots for this README. |
| `backend/` | Python API (FastAPI + SQLAlchemy). |
| `frontend/` | Dashboard (React + Vite + Tailwind + Recharts). |
| `extension/` | The Chrome extension. |

## Development

```bash
cd backend && uv run pytest                    # backend tests
cd backend && uv run python -m app.discovery   # one job search from the terminal
cd frontend && npm run dev                     # dashboard with hot reload on :5173 (needs the API on :8000)
```

<details>
<summary><b>Build history</b></summary>
<br>

| Phase | Status | What it added |
|---|---|---|
| 1 | Complete | Foundation: knowledge base, tracker, dashboard |
| 2 | Complete | Finding jobs on company career sites, rule filters, Gemini matching |
| 3 | Complete | Filling forms in the app's Chrome (Greenhouse, Lever, Ashby) |
| 3b | Complete | Job boards through public pages + the Chrome extension |
| 4 | Complete | Gmail tracking (read-only) and notifications |
| 4b | Complete | Adding applications from your inbox, duplicates, dismissed senders |

</details>
