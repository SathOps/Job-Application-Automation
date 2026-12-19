import type { AppStatus } from "./api";

export type Tone = "neutral" | "accent" | "good" | "warning" | "serious" | "critical";

export const STATUS_META: Record<AppStatus, { label: string; tone: Tone; hint: string }> = {
  queued: { label: "Lined up", tone: "neutral", hint: "Not sent yet: waiting for the app to fill in the form" },
  needs_input: { label: "Needs your answer", tone: "warning", hint: "Paused on a question you haven't answered before" },
  needs_review: { label: "Apply yourself", tone: "warning", hint: "A site the app can't fill yet: open the posting and apply yourself" },
  ready_to_submit: { label: "Ready to submit", tone: "warning", hint: "Filled in Chrome: check it and press Submit yourself" },
  practiced: { label: "Practiced", tone: "neutral", hint: "Filled in an earlier practice run (not submitted)" },
  submitted: { label: "Waiting to hear back", tone: "accent", hint: "Sent to the company: no reply yet" },
  interview: { label: "Interview", tone: "good", hint: "Interview invite received" },
  offer: { label: "Offer", tone: "good", hint: "Offer received" },
  rejected: { label: "Rejected", tone: "critical", hint: "Rejection received" },
  withdrawn: { label: "Withdrawn", tone: "neutral", hint: "You withdrew it" },
  failed: { label: "Failed", tone: "serious", hint: "The form filler hit an error" },
};

export const STATUS_ORDER: AppStatus[] = [
  "needs_input",
  "needs_review",
  "ready_to_submit",
  "queued",
  "practiced",
  "submitted",
  "interview",
  "offer",
  "rejected",
  "failed",
  "withdrawn",
];


export const SOURCE_LABEL: Record<string, string> = {
  greenhouse: "Greenhouse",
  lever: "Lever",
  ashby: "Ashby",
  keka: "Keka",
  workday: "Workday",
  smartrecruiters: "SmartRecruiters",
  other: "Other site",
  career_site: "Company site",
  linkedin: "LinkedIn",
  naukri: "Naukri",
  internshala: "Internshala",
  unstop: "Unstop",
  wellfound: "Wellfound",
  company_career_sites: "Company career sites",
  email: "From your inbox",
};

export const FAMILY_LABEL: Record<string, string> = {
  agentic_ai_engineer: "Agentic AI Engineer",
  ai_engineer: "AI Engineer",
  ai_ml_engineer: "AI/ML Engineer",
  software_engineer: "Software Engineer",
  ml_engineer: "ML Engineer",
  data_scientist: "Data Scientist / Analyst",
  full_stack_developer: "Full-stack Developer",
  graphic_designer: "Graphic Designer",
  ui_ux_designer: "UI/UX Designer",
  product_executive: "Product Executive",
};

// API timestamps are naive UTC.
export function parseUtc(iso: string): Date {
  return new Date(/[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`);
}

export function relTime(iso: string | null): string {
  if (!iso) return "—";
  const diff = (Date.now() - parseUtc(iso).getTime()) / 1000;
  if (diff < 60) return "just now";
  const mins = Math.round(diff / 60);
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.round(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  const days = Math.round(hrs / 24);
  if (days < 30) return `${days}d ago`;
  return parseUtc(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

export function fullDate(iso: string | null): string {
  if (!iso) return "—";
  return parseUtc(iso).toLocaleString(undefined, {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

export function cx(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" ");
}

export function greeting(): string {
  const h = new Date().getHours();
  if (h < 5) return "Working late";
  if (h < 12) return "Good morning";
  if (h < 17) return "Good afternoon";
  return "Good evening";
}
