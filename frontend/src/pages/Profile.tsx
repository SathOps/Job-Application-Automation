import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, EyeOff, FileText, Info, Lock, XCircle } from "lucide-react";
import { api } from "../api";
import { Button, Card, ErrorBox, Loading, PageHeader } from "../components";

function Chips({ items, empty = "None" }: { items: string[]; empty?: string }) {
  if (!items.length) return <span className="text-sm text-ink-3">{empty}</span>;
  return (
    <div className="flex flex-wrap gap-1.5">
      {items.map((i) => (
        <span key={i} className="rounded-md border border-line bg-surface-2 px-2 py-0.5 text-xs text-ink">{i}</span>
      ))}
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid gap-1 py-2.5 sm:grid-cols-[180px_1fr] sm:gap-4">
      <dt className="text-xs text-ink-3 sm:pt-0.5">{label}</dt>
      <dd className="text-sm text-ink">{children}</dd>
    </div>
  );
}

export default function Profile() {
  const [showAi, setShowAi] = useState(false);
  const p = useQuery({ queryKey: ["profile"], queryFn: api.profile });
  const ai = useQuery({ queryKey: ["ai-view"], queryFn: api.aiView, enabled: showAi });

  if (p.isLoading) return <Loading />;
  if (p.error) return <ErrorBox error={p.error} />;
  const d = p.data!;
  const t = d.targeting;
  const s = d.settings;
  const present = d.resumes.filter((r) => r.present).length;

  return (
    <>
      <PageHeader
        title={d.name}
        subtitle={`${d.education.degree} · ${d.education.institution.split(" (")[0]} · CGPA ${d.education.cgpa} · ${d.location}`}
      />

      {d.readiness.length > 0 && (
        <Card title="Before automated applying starts" className="mb-4">
          <ul className="space-y-3">
            {d.readiness.map((r) => (
              <li key={r.title} className="flex items-start gap-3 text-sm">
                {r.level === "blocker" ? (
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-label="Blocker" />
                ) : (
                  <Info className="mt-0.5 h-4 w-4 shrink-0 text-ink-3" aria-label="Info" />
                )}
                <div>
                  <p className="font-medium text-ink">{r.title}</p>
                  <p className="text-ink-2">{r.detail}</p>
                </div>
              </li>
            ))}
          </ul>
        </Card>
      )}

      <div className="grid gap-4 lg:grid-cols-2">
        <Card title={`Resumes · ${present} of ${d.resumes.length} in place`}>
          <ul className="divide-y divide-line">
            {d.resumes.map((r) => (
              <li key={r.key} className="flex items-center gap-3 py-2.5">
                <span className="tabular w-5 text-xs text-ink-3">{r.rank}</span>
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium text-ink">{r.label}</p>
                  <p className="flex items-center gap-1 truncate text-xs text-ink-3">
                    <FileText className="h-3 w-3" aria-hidden /> resumes/{r.resume}
                  </p>
                </div>
                {r.present ? (
                  <span className="inline-flex items-center gap-1 text-xs font-medium text-ink"><CheckCircle2 className="h-4 w-4 text-good" aria-hidden /> In place</span>
                ) : (
                  <span className="inline-flex items-center gap-1 text-xs font-medium text-ink-2"><XCircle className="h-4 w-4 text-critical" aria-hidden /> Missing</span>
                )}
              </li>
            ))}
          </ul>
        </Card>

        <Card title="What it applies for">
          <dl className="-my-2.5 divide-y divide-line">
            <Field label="Job types">{t.job_types.map((j) => (j === "full_time" ? "Full-time" : "Internship")).join(" · ")}</Field>
            <Field label="Locations (ranked)"><Chips items={[...t.locations, ...(t.remote_ok ? ["Remote"] : [])]} /></Field>
            {!!t.avoid_locations?.length && (
              <Field label="Never in">
                <Chips items={t.avoid_locations} />
                <span className="mt-1 block text-xs text-ink-3">Kept only when the post also lists a city you want</span>
              </Field>
            )}
            {!!d.work_authorization?.length && (
              <Field label="Work authorization">
                <ul className="space-y-0.5 text-sm">
                  {d.work_authorization.map((w) => (
                    <li key={w.country}>
                      <span className="text-ink">{w.country}:</span>{" "}
                      <span className="text-ink-2">
                        {w.sponsorship ? "needs sponsorship" : "no sponsorship needed"} · {w.visa ? "needs a visa" : "no visa needed"}
                      </span>
                    </li>
                  ))}
                </ul>
              </Field>
            )}
            <Field label="Minimum stipend">{t.min_stipend_inr_per_month ? `₹${t.min_stipend_inr_per_month.toLocaleString("en-IN")}/month` : "—"}</Field>
            <Field label="Minimum CTC">{t.min_ctc_lpa ? `₹${t.min_ctc_lpa} LPA` : "—"}</Field>
            <Field label="Dream companies"><Chips items={t.dream_companies} /></Field>
            <Field label="Never apply to (roles)"><Chips items={t.avoid_roles} /></Field>
            <Field label="Never apply to (companies)"><Chips items={t.blacklist} /></Field>
            <Field label="Daily limit">{t.max_applications_per_day ?? "Gemini free-tier quota"}</Field>
          </dl>
        </Card>

        <Card title="How it behaves">
          <dl className="-my-2.5 divide-y divide-line">
            <Field label="Submitting">{s.submitting === "safe" ? "Automatic on Greenhouse (no account) when every answer is from your profile or saved answers; anything with AI-written answers, a CAPTCHA or a missing answer is left open in Chrome for you" : "Never: the app fills forms in Chrome and leaves them open; you press Submit"}</Field>
            <Field label="Fills on its own"><Chips items={["Greenhouse"]} /></Field>
            <Field label="Lever, Ashby & Keka">The Chrome extension's "Fill the next 5 forms" button opens and fills them in your own Chrome, and Keka forms also open and fill by themselves in background tabs (up to 5 at a time; switch it off in the extension); you press Submit. Lever and Ashby reject automated browsers, and Keka (Indian companies) ends every form with a CAPTCHA you type</Field>
            <Field label="Job boards & account sites">You open the form and press the extension's "Fill this page" button, in your own Chrome</Field>
            <Field label="New questions">{s.pause_on_new_questions ? "Pause and ask you" : "Answered by the AI"}</Field>
            <Field label="Gmail tracking">{s.gmail_status_tracking ? "On (Phase 4)" : "Off"}</Field>
            <Field label="Notifications"><Chips items={s.notifications.map((n) => (n === "mac" ? "Mac" : n[0].toUpperCase() + n.slice(1)))} /></Field>
            <Field label="AI">{`${s.ai_provider[0].toUpperCase()}${s.ai_provider.slice(1)} (${s.ai_tier} tier)`}</Field>
          </dl>
        </Card>

        <Card title="Privacy">
          <p className="mb-3 flex items-start gap-2 text-sm text-ink-2">
            <Lock className="mt-0.5 h-4 w-4 shrink-0 text-ink-3" aria-hidden />
            These fields are typed into forms on your Mac and are never sent to the AI:
          </p>
          <Chips items={d.private_fields} />
          <Button size="sm" className="mt-4" onClick={() => setShowAi((v) => !v)}>
            <EyeOff className="h-3.5 w-3.5" /> {showAi ? "Hide" : "Show"} exactly what the AI can see
          </Button>
          {showAi && (
            <pre className="mt-3 max-h-96 overflow-auto rounded-lg bg-surface-2 p-3 text-[11px] leading-relaxed text-ink-2">
              {ai.isLoading ? "Loading…" : JSON.stringify(ai.data, null, 2)}
            </pre>
          )}
        </Card>
      </div>

      <p className="mt-6 text-xs text-ink-3">
        Knowledge base: <code className="rounded bg-surface-2 px-1 py-0.5">{d.profile_path}</code> · {d.counts.experience} experiences ·{" "}
        {d.counts.projects} projects · {d.counts.certifications} certifications. Edit that file to change what the app says about you.
      </p>
    </>
  );
}
