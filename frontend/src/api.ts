export type AppStatus =
  | "queued"
  | "needs_input"
  | "needs_review"
  | "ready_to_submit"
  | "practiced"
  | "submitted"
  | "interview"
  | "offer"
  | "rejected"
  | "withdrawn"
  | "failed";

export type SubmitMode = "auto" | "manual" | "review";

export interface Job {
  id: number;
  source: string;
  url: string;
  company: string;
  title: string;
  location: string | null;
  job_type: "internship" | "full_time" | "unknown";
  compensation: string | null;
  role_family: string | null;
  match_score: number | null;
  match_reason: string | null;
  posted_at: string | null;
  discovered_at: string;
}

export interface Application {
  id: number;
  status: AppStatus;
  submit_mode: SubmitMode;
  role_family: string | null;
  resume_file: string | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
  submitted_at: string | null;
  is_dream: boolean;
  fill_method: "app" | "extension";
  job: Job;
}

export interface MailStatus {
  configured: boolean;
  address: string | null;
  enabled: boolean;
  channels: string[];
  checking: boolean;
  last_result: { seen: number; job_emails: number; updated: number; added?: number; unmatched: number; notified: number; checked_at: string } | null;
  last_error: { at: string; error: string } | null;
  counts: Record<string, number>;
  unmatched: number;
}

export interface MailItem {
  id: number;
  received_at: string | null;
  sender: string | null;
  subject: string | null;
  snippet: string | null;
  kind: "received" | "interview" | "assessment" | "rejected" | "offer" | "other";
  label: string;
  applied: boolean;
  ignored: boolean;
  match_note: string | null;
  application_id: number | null;
  application: { company: string; title: string; status: AppStatus; added_from_email: boolean } | null;
  gmail_url?: string | null;
  due_at?: string | null;
}

export interface AssistStatus {
  last_seen: string | null;
  waiting: Record<string, number>;
  today: Record<string, number>;
  limits: Record<string, number>;
  extension_dir: string;
}

export interface AppEvent {
  id: number;
  at: string;
  kind: string;
  from_status: string | null;
  to_status: string | null;
  message: string | null;
}

export interface FilledAnswer {
  position: number;
  label: string;
  kind: string;
  required: boolean;
  value: string | null;
  source: "profile" | "answer_bank" | "ai" | "resume" | "tracker" | "skipped" | "missing" | "error";
  note: string | null;
}

export interface ApplicationDetail extends Application {
  events: AppEvent[];
  questions: { id: number; text: string; status: "pending" | "answered" }[];
  answers: FilledAnswer[];
  allowed_next: AppStatus[];
  has_screenshot: boolean;
  filled_at: string | null;
  apply_supported: boolean;
}

export interface ApplyRunOut {
  id: number;
  mode: "practice" | "live";
  status: "running" | "done" | "failed";
  started_at: string;
  finished_at: string | null;
  processed: number;
  practiced: number;
  submitted: number;
  paused: number;
  failed: number;
  errors: string[] | null;
  progress: string | null;
}

export interface ApplyStatus {
  running: boolean;
  current: ApplyRunOut | null;
  last: ApplyRunOut | null;
  batch_size: number;
  instant: boolean;
  overnight_at: string | null;
  overnight_next: string | null;
  queued: number;
  ready_to_submit: number;
  resumes_present: number;
  resumes_total: number;
  ai_configured: boolean;
}

export interface Question {
  id: number;
  text: string;
  field_type: string;
  options: string[] | null;
  answer: string | null;
  status: "pending" | "answered";
  times_used: number;
  created_at: string;
  answered_at: string | null;
  waiting_applications: number;
  companies: string[];
}

export interface LabelCount {
  key: string;
  label: string;
  count: number;
}

export interface Stats {
  total_applications: number;
  by_status: Record<AppStatus, number>;
  needs_you: number;
  pending_questions: number;
  submitted_total: number;
  responses: number;
  interviews: number;
  offers: number;
  response_rate: number | null;
  jobs_found: number;
  jobs_skipped: number;
  per_day: { date: string; count: number }[];
  by_family: LabelCount[];
  by_source: LabelCount[];
}

export interface ProfileSummary {
  name: string;
  preferred_name: string;
  email: string;
  location: string;
  education: { degree: string; institution: string; end: string; cgpa: number };
  links: Record<string, string>;
  counts: { experience: number; projects: number; certifications: number };
  targeting: {
    job_types: string[];
    avoid_roles: string[];
    locations: string[];
    remote_ok: boolean;
    min_stipend_inr_per_month: number | null;
    min_ctc_lpa: number | null;
    dream_companies: string[];
    blacklist: string[];
    max_applications_per_day: number | null;
    avoid_locations?: string[];
  };
  work_authorization?: { country: string; sponsorship: boolean; visa: boolean }[];
  settings: Record<string, unknown> & {
    platforms: string[];
    notifications: string[];
    gmail_status_tracking: boolean;
    pause_on_new_questions: boolean;
    submitting?: string;
    ai_provider: string;
    ai_tier: string;
  };
  resumes: { rank: number; key: string; label: string; resume: string; present: boolean }[];
  readiness: { level: "blocker" | "info"; title: string; detail: string }[];
  private_fields: string[];
  profile_path: string;
}

export type JobStatus = "new" | "matched" | "skipped" | "applied";

export interface JobRow extends Job {
  status: JobStatus;
  skip_reason: string | null;
  priority: number | null;
  remote: boolean;
  application_id: number | null;
  is_dream: boolean;
}

export interface JobDetail extends JobRow {
  description: string | null;
  apply_url: string | null;
}

export interface RunOut {
  id: number;
  trigger: string;
  status: "running" | "done" | "failed";
  started_at: string;
  finished_at: string | null;
  companies_checked: number;
  jobs_seen: number;
  jobs_new: number;
  jobs_matched: number;
  jobs_skipped: number;
  apps_queued: number;
  ai_requests: number;
  matcher: string | null;
  errors: string[] | null;
  progress: string | null;
}

export interface DiscoveryStatus {
  running: boolean;
  current: RunOut | null;
  last: RunOut | null;
  next_run_at: string | null;
  interval_hours: number;
  quick_minutes: number | null;
  ai_configured: boolean;
  ai_requests_today: number;
  ai_daily_limit: number;
  ai_exhausted_today: boolean;
  companies: number;
  backlog: number;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
  });
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const body = await res.json();
      msg = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body);
    } catch {
      /* keep statusText */
    }
    throw new ApiError(res.status, msg);
  }
  return res.json() as Promise<T>;
}

export interface ListParams {
  status?: AppStatus[];
  family?: string;
  source?: string;
  q?: string;
  sort?: "updated" | "submitted" | "company" | "score" | "priority";
  limit?: number;
  offset?: number;
}

export const api = {
  stats: (days = 30) => request<Stats>(`/api/stats?days=${days}`),
  applications: (p: ListParams = {}) => {
    const qs = new URLSearchParams();
    p.status?.forEach((s) => qs.append("status", s));
    if (p.family) qs.set("family", p.family);
    if (p.source) qs.set("source", p.source);
    if (p.q) qs.set("q", p.q);
    if (p.sort) qs.set("sort", p.sort);
    qs.set("limit", String(p.limit ?? 100));
    if (p.offset) qs.set("offset", String(p.offset));
    return request<{ total: number; items: Application[] }>(`/api/applications?${qs}`);
  },
  application: (id: number) => request<ApplicationDetail>(`/api/applications/${id}`),
  setStatus: (id: number, status: AppStatus, message?: string) =>
    request<ApplicationDetail>(`/api/applications/${id}/status`, {
      method: "PATCH",
      body: JSON.stringify({ status, message }),
    }),
  addNote: (id: number, message: string) =>
    request<ApplicationDetail>(`/api/applications/${id}/notes`, {
      method: "POST",
      body: JSON.stringify({ message }),
    }),
  queue: () => request<Application[]>("/api/queue"),
  applyStatus: () => request<ApplyStatus>("/api/apply/status"),
  securityCodes: () =>
    request<{ codes: { company: string; code: string; received_at: string; subject: string; title: string | null }[]; error?: string }>(
      "/api/mail/codes",
    ),
  applySettings: (body: { batch_size?: number }) =>
    request<ApplyStatus>("/api/apply/settings", { method: "PUT", body: JSON.stringify(body) }),
  runApply: (appId?: number) =>
    request<{ run_id: number }>(`/api/apply/run${appId ? `?app_id=${appId}` : ""}`, { method: "POST" }),
  applyRuns: (limit = 10) => request<ApplyRunOut[]>(`/api/apply/runs?limit=${limit}`),
  mailStatus: () => request<MailStatus>("/api/mail/status"),
  mailCheck: () => request<{ started: boolean }>("/api/mail/check", { method: "POST" }),
  mailEmails: (unmatched = false) => request<MailItem[]>(`/api/mail/emails${unmatched ? "?unmatched=true" : ""}`),
  mailLink: (id: number, applicationId: number) =>
    request<MailItem>(`/api/mail/emails/${id}/link`, { method: "POST", body: JSON.stringify({ application_id: applicationId }) }),
  mailIgnore: (id: number) => request<MailItem>(`/api/mail/emails/${id}/ignore`, { method: "POST" }),
  mailLinks: (id: number) =>
    request<{ links: { url: string; text: string; action: boolean }[]; error?: string }>(`/api/mail/emails/${id}/links`),
  testNotification: () => request<{ sent: boolean; channels: string; error: string | null }>("/api/mail/test-notification", { method: "POST" }),
  assistStatus: () => request<AssistStatus>("/api/assist/status"),
  stopFill: () => request<{ stopping: boolean }>("/api/apply/stop", { method: "POST" }),
  refill: (id: number) => request<ApplicationDetail>(`/api/applications/${id}/refill`, { method: "POST" }),
  screenshotUrl: (id: number, v?: string | null) => `/api/applications/${id}/screenshot${v ? `?v=${encodeURIComponent(v)}` : ""}`,
  skipQuestion: (id: number) =>
    request<{ withdrawn_application_ids: number[] }>(`/api/questions/${id}/skip`, { method: "POST" }),
  questions: (status: "pending" | "answered" | "all" = "pending") =>
    request<Question[]>(`/api/questions?status=${status}`),
  answer: (id: number, answer: string) =>
    request<{ question: Question; resumed_application_ids: number[] }>(`/api/questions/${id}/answer`, {
      method: "POST",
      body: JSON.stringify({ answer }),
    }),
  jobs: (p: { status?: JobStatus | "all"; family?: string; q?: string; limit?: number; offset?: number } = {}) => {
    const qs = new URLSearchParams();
    qs.set("status", p.status ?? "matched");
    if (p.family) qs.set("family", p.family);
    if (p.q) qs.set("q", p.q);
    qs.set("limit", String(p.limit ?? 200));
    if (p.offset) qs.set("offset", String(p.offset));
    return request<{ total: number; counts: Record<JobStatus, number>; items: JobRow[] }>(`/api/jobs?${qs}`);
  },
  job: (id: number) => request<JobDetail>(`/api/jobs/${id}`),
  queueJob: (id: number) => request<Application>(`/api/jobs/${id}/queue`, { method: "POST" }),
  skipJob: (id: number) => request<JobRow>(`/api/jobs/${id}/skip`, { method: "POST" }),
  discoveryStatus: () => request<DiscoveryStatus>("/api/discovery/status"),
  runDiscovery: () => request<{ run_id: number }>("/api/discovery/run", { method: "POST" }),
  runs: (limit = 10) => request<RunOut[]>(`/api/discovery/runs?limit=${limit}`),
  profile: () => request<ProfileSummary>("/api/profile/summary"),
  aiView: () => request<Record<string, unknown>>("/api/profile/ai-view"),
};
