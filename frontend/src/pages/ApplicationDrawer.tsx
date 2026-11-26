import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, FileText, ImageIcon, MessageCircleQuestion, Play, X } from "lucide-react";
import { api, type AppStatus, type FilledAnswer } from "../api";
import { Button, DreamStar, ErrorBox, Loading, StatusBadge } from "../components";
import { FAMILY_LABEL, SOURCE_LABEL, STATUS_META, cx, fullDate, relTime } from "../lib";

export function useInvalidateAll() {
  // also refreshes the applier/finder bars
  const qc = useQueryClient();
  return () => {
    for (const key of ["stats", "applications", "queue", "questions", "application"]) {
      qc.invalidateQueries({ queryKey: [key] });
    }
  };
}

// Statuses you'd set by hand; the rest (needs answer, practiced, …) are set by the app itself.
const USER_STATUSES: AppStatus[] = ["queued", "submitted", "interview", "offer", "rejected", "withdrawn"];

const SOURCE_TAG: Record<FilledAnswer["source"], { text: string; cls: string }> = {
  profile: { text: "Profile", cls: "text-ink-2" },
  answer_bank: { text: "Your answer", cls: "text-ink-2" },
  tracker: { text: "Tracker", cls: "text-ink-2" },
  resume: { text: "Resume", cls: "text-ink-2" },
  ai: { text: "AI-written", cls: "text-accent-ink" },
  skipped: { text: "Left blank", cls: "text-ink-3" },
  missing: { text: "Needs you", cls: "text-ink font-medium" },
  error: { text: "Couldn't fill", cls: "text-critical" },
};

function FilledAnswers({ id, answers, hasShot, filledAt }: { id: number; answers: FilledAnswer[]; hasShot: boolean; filledAt: string | null }) {
  const [all, setAll] = useState(false);
  if (!answers.length && !hasShot) return null;
  const shown = all ? answers : answers.filter((a) => a.source !== "skipped");
  return (
    <section>
      <h3 className="mb-2 text-xs font-semibold tracking-wide text-ink-3 uppercase">What the app filled in{filledAt ? ` · ${relTime(filledAt)}` : ""}</h3>
      {hasShot && (
        <a href={api.screenshotUrl(id, filledAt)} target="_blank" rel="noreferrer"
           className="mb-3 block overflow-hidden rounded-lg border border-line hover:border-line-strong" title="Open the full screenshot">
          <img src={api.screenshotUrl(id, filledAt)} alt="Screenshot of the filled-in form" className="max-h-56 w-full object-cover object-top" />
          <span className="flex items-center gap-1.5 border-t border-line bg-surface-2 px-3 py-1.5 text-xs text-ink-2"><ImageIcon className="h-3.5 w-3.5" /> Full-page screenshot</span>
        </a>
      )}
      <div className="overflow-hidden rounded-lg border border-line">
        <table className="w-full text-xs">
          <tbody className="divide-y divide-line">
            {shown.map((a) => (
              <tr key={a.position} className="align-top">
                <td className="w-2/5 px-3 py-2 text-ink-2">{a.label}{a.required && <span className="text-ink-3"> *</span>}</td>
                <td className="px-3 py-2 text-ink">
                  <span className="line-clamp-4 whitespace-pre-line">{a.value ?? "—"}</span>
                  {a.note && <span className="mt-0.5 block text-ink-3">{a.note}</span>}
                </td>
                <td className={cx("px-3 py-2 text-right whitespace-nowrap", SOURCE_TAG[a.source]?.cls)}>{SOURCE_TAG[a.source]?.text ?? a.source}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {answers.length !== shown.length || all ? (
        <button onClick={() => setAll((v) => !v)} className="mt-1.5 text-xs text-accent-ink hover:underline">
          {all ? "Hide blank optional fields" : `Show ${answers.length - shown.length} blank optional fields`}
        </button>
      ) : null}
    </section>
  );
}

export default function ApplicationDrawer({ id, onClose }: { id: number | null; onClose: () => void }) {
  const invalidate = useInvalidateAll();
  const qcRef = useQueryClient();
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["application", id], queryFn: () => api.application(id!), enabled: id !== null });

  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    setNote("");
    setError(null);
    if (id === null) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && closeRef.current();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [id]);

  const statusM = useMutation({
    mutationFn: (s: AppStatus) => api.setStatus(id!, s),
    onSuccess: () => {
      setError(null);
      invalidate();
    },
    onError: (e) => setError(e instanceof Error ? e.message : String(e)),
  });
  const refillM = useMutation({
    mutationFn: () => api.refill(id!),
    onSuccess: invalidate,
    onError: (e) => setError(e instanceof Error ? e.message : String(e)),
  });
  const fillNow = useMutation({
    mutationFn: () => api.runApply(id!),
    onSuccess: () => { invalidate(); qcRef.invalidateQueries({ queryKey: ["apply-status"] }); },
    onError: (e) => setError(e instanceof Error ? e.message : String(e)),
  });
  const noteM = useMutation({
    mutationFn: () => api.addNote(id!, note),
    onSuccess: () => {
      setNote("");
      invalidate();
    },
  });

  if (id === null) return null;
  const a = q.data;

  return (
    <div className="fixed inset-0 z-50 flex justify-end" role="dialog" aria-modal="true">
      <button className="absolute inset-0 bg-black/30 backdrop-blur-[1px]" onClick={onClose} aria-label="Close" />
      <div className="relative flex h-full w-full max-w-lg flex-col overflow-y-auto border-l border-line bg-surface shadow-2xl">
        <div className="sticky top-0 z-10 flex items-center justify-between border-b border-line bg-surface px-5 py-3">
          <p className="text-xs font-medium text-ink-3">Application #{id}</p>
          <button onClick={onClose} className="rounded-lg p-1.5 text-ink-2 hover:bg-surface-2" aria-label="Close">
            <X className="h-4 w-4" />
          </button>
        </div>
        {q.isLoading && <Loading />}
        {q.error && <div className="p-5"><ErrorBox error={q.error} /></div>}
        {a && (
          <div className="space-y-6 p-5">
            <div>
              <div className="flex items-center gap-2">
                <h2 className="text-lg font-semibold text-ink">{a.job.company}</h2>
                {a.is_dream && <DreamStar />}
              </div>
              <p className="text-sm text-ink-2">{a.job.title}</p>
              <div className="mt-3 flex flex-wrap items-center gap-2">
                <StatusBadge status={a.status} size="md" />
                {a.job.url && <a
                  href={a.job.url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 text-sm font-medium text-accent-ink hover:underline"
                >
                  Open job posting <ExternalLink className="h-3.5 w-3.5" />
                </a>}
              </div>
              <p className="mt-2 text-xs text-ink-3">{STATUS_META[a.status].hint}</p>
            </div>

            <dl className="grid grid-cols-2 gap-x-4 gap-y-3 text-sm">
              {[
                ["Role family", FAMILY_LABEL[a.role_family ?? ""] ?? "—"],
                ["Source", SOURCE_LABEL[a.job.source] ?? a.job.source],
                ["Location", a.job.location ?? "—"],
                ["Type", a.job.job_type === "full_time" ? "Full-time" : a.job.job_type === "internship" ? "Internship" : "—"],
                ["Pay", a.job.compensation ?? "Not listed"],
                ["Match", a.job.match_score === null ? "—" : `${Math.round(a.job.match_score * 100)}%`],
                ["Submitted", fullDate(a.submitted_at)],
              ].map(([k, v]) => (
                <div key={k}>
                  <dt className="text-xs text-ink-3">{k}</dt>
                  <dd className="mt-0.5 text-ink">{v}</dd>
                </div>
              ))}
            </dl>

            {a.resume_file && (
              <p className="flex items-center gap-2 rounded-lg bg-surface-2 px-3 py-2 text-sm text-ink-2">
                <FileText className="h-4 w-4 text-ink-3" aria-hidden /> Resume: <span className="text-ink">{a.resume_file}</span>
              </p>
            )}
            {a.job.match_reason && <p className="text-sm text-ink-2">{a.job.match_reason}</p>}

            {a.questions.length > 0 && (
              <section>
                <h3 className="mb-2 text-xs font-semibold tracking-wide text-ink-3 uppercase">Questions on this form</h3>
                <ul className="space-y-1.5">
                  {a.questions.map((qq) => (
                    <li key={qq.id} className="flex items-start gap-2 text-sm">
                      <MessageCircleQuestion className={cx("mt-0.5 h-4 w-4 shrink-0", qq.status === "pending" ? "text-warning" : "text-good")} aria-hidden />
                      <span className="text-ink">{qq.text}</span>
                      <span className="ml-auto shrink-0 text-xs text-ink-3">{qq.status === "pending" ? "Needs answer" : "Answered"}</span>
                    </li>
                  ))}
                </ul>
              </section>
            )}

            <FilledAnswers id={a.id} answers={a.answers} hasShot={a.has_screenshot} filledAt={a.filled_at} />

            {(a.status === "queued" || a.status === "ready_to_submit" || a.status === "practiced" || a.status === "failed") && a.apply_supported && (
              <div className="flex flex-wrap gap-2 rounded-lg bg-surface-2 p-3">
                {a.status === "queued" ? (
                  <Button size="sm" disabled={fillNow.isPending} onClick={() => fillNow.mutate()}>
                    <Play className="h-3.5 w-3.5" /> Fill this one now
                  </Button>
                ) : (
                  <Button size="sm" disabled={refillM.isPending} onClick={() => refillM.mutate()}
                          title="Puts it back in the queue; the next run fills it again in a fresh Chrome tab">
                    Fill again
                  </Button>
                )}
                <p className="w-full text-xs text-ink-3">
                  {a.status === "ready_to_submit"
                    ? "Filled in a Chrome tab. Check it and press Submit there; the app notices and marks it submitted. Closed the tab? Fill it again."
                    : "Opens it in Chrome and fills it in. The app never presses Submit: you do."}
                </p>
              </div>
            )}

            {a.allowed_next.some((s) => USER_STATUSES.includes(s)) && (
              <section>
                <h3 className="mb-2 text-xs font-semibold tracking-wide text-ink-3 uppercase">Change status</h3>
                <div className="flex flex-wrap gap-2">
                  {a.allowed_next.filter((s) => USER_STATUSES.includes(s) && s !== "queued").map((s) => (
                    <Button key={s} size="sm" variant={s === "withdrawn" ? "danger" : "secondary"}
                            disabled={statusM.isPending} onClick={() => statusM.mutate(s)}>
                      {s === "submitted" ? "I submitted it" : STATUS_META[s].label}
                    </Button>
                  ))}
                </div>
              </section>
            )}
            {error && <p className="text-sm text-critical">{error}</p>}

            <section>
              <h3 className="mb-3 text-xs font-semibold tracking-wide text-ink-3 uppercase">Timeline</h3>
              <ol className="relative space-y-4 border-l border-line pl-5">
                {[...a.events].reverse().map((e) => (
                  <li key={e.id} className="relative">
                    <span className="absolute top-1.5 -left-[25px] h-2 w-2 rounded-full bg-line-strong ring-4 ring-surface" />
                    <p className="text-sm text-ink">
                      {e.kind === "note" ? "Note" : e.to_status ? STATUS_META[e.to_status as AppStatus]?.label ?? e.to_status : e.kind}
                      {e.message && <span className="text-ink-2"> · {e.message}</span>}
                    </p>
                    <p className="text-xs text-ink-3" title={fullDate(e.at)}>{relTime(e.at)}</p>
                  </li>
                ))}
              </ol>
            </section>

            <section>
              <h3 className="mb-2 text-xs font-semibold tracking-wide text-ink-3 uppercase">Add a note</h3>
              <textarea
                value={note}
                onChange={(e) => setNote(e.target.value)}
                rows={2}
                placeholder="e.g. Recruiter call on Friday"
                className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink placeholder:text-ink-3 focus:border-accent focus:outline-none"
              />
              <Button className="mt-2" size="sm" disabled={!note.trim() || noteM.isPending} onClick={() => noteM.mutate()}>
                Save note
              </Button>
            </section>
          </div>
        )}
      </div>
    </div>
  );
}
