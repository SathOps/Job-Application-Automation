import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Loader2, Moon, PenLine, Zap } from "lucide-react";
import { api } from "./api";
import { Button } from "./components";
import { relTime } from "./lib";

export function useApplyStatus() {
  const qc = useQueryClient();
  return useQuery({
    queryKey: ["apply-status"],
    queryFn: async () => {
      const s = await api.applyStatus();
      for (const k of ["stats", "applications", "queue", "questions", "application"]) qc.invalidateQueries({ queryKey: [k] });
      return s;
    },
    refetchInterval: (q) => (q.state.data?.running ? 3000 : 30_000),
  });
}

function overnightLabel(iso: string): string {
  const d = new Date(iso);
  const t = d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  const today = new Date();
  const tomorrow = new Date(today.getFullYear(), today.getMonth(), today.getDate() + 1);
  if (d.toDateString() === today.toDateString()) return d.getHours() < 12 ? `this morning at ${t}` : `today at ${t}`;
  if (d.toDateString() === tomorrow.toDateString()) return d.getHours() < 12 ? `tomorrow morning at ${t}` : `tomorrow at ${t}`;
  return d.toLocaleString(undefined, { weekday: "short", hour: "numeric", minute: "2-digit" });
}

/** "Fill forms now": opens Chrome, fills queued forms and leaves them open. The app never presses Submit. */
export function ApplierBar() {
  const qc = useQueryClient();
  const st = useApplyStatus();
  const refresh = () => qc.invalidateQueries({ queryKey: ["apply-status"] });
  const run = useMutation({ mutationFn: () => api.runApply(), onSettled: refresh });
  const stop = useMutation({ mutationFn: api.stopFill, onSettled: refresh });
  const s = st.data;
  if (!s) return null;
  const running = s.running || run.isPending;
  const watching = running && (s.current?.progress ?? "").startsWith("Chrome is open");
  const last = s.last;

  return (
    <div className="card p-4">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
        <div className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-accent-soft">
          {running && !watching ? <Loader2 className="h-4 w-4 animate-spin text-accent" aria-hidden /> : <PenLine className="h-4 w-4 text-accent" aria-hidden />}
        </div>
        <div className="min-w-0 flex-1 text-sm">
          {running ? (
            <>
              <p className="font-medium text-ink">{watching ? "Your turn: forms are open in Chrome" : "Filling forms in a Chrome window…"}</p>
              <p className="text-xs text-ink-2">{s.current?.progress ?? "Opening Chrome…"}</p>
            </>
          ) : (
            <>
              <p className="font-medium text-ink">The app fills forms; it submits only the safe ones</p>
              <p className="line-clamp-2 text-xs text-ink-3">
                <span className="tabular">{s.queued}</span> queued · <span className="tabular">{s.ready_to_submit}</span> filled and waiting for you
                {last && ` · last run ${relTime(last.finished_at ?? last.started_at)}: ${last.practiced} filled, ${last.submitted} submitted, ${last.paused} need you${last.failed ? `, ${last.failed} failed` : ""}`}
              </p>
              {s.instant && (
                <p className="mt-0.5 flex items-center gap-1 text-xs text-ink-3">
                  <Zap className="h-3 w-3 shrink-0" aria-hidden /> Applies as soon as a job is found, at any hour while the Mac is awake.
                </p>
              )}
              {s.overnight_next && (
                <p className="mt-0.5 flex items-center gap-1 text-xs text-ink-3">
                  <Moon className="h-3 w-3" aria-hidden /> Next overnight fill: {overnightLabel(s.overnight_next)}. Forms wait in Chrome for you to submit.
                </p>
              )}
            </>
          )}
        </div>
        {watching ? (
          <Button size="sm" disabled={stop.isPending} onClick={() => stop.mutate()}
                  title="Closes the Chrome window. Forms you haven't submitted stay 'Ready to submit' and can be filled again.">
            I'm done
          </Button>
        ) : (
          <Button variant="primary" size="sm" disabled={running || s.queued === 0} onClick={() => run.mutate()}
                  title={s.queued === 0 ? "Nothing queued" : `Fills up to ${s.batch_size} forms`}>
            {running ? "Filling…" : "Fill forms now"}
          </Button>
        )}
      </div>
      {s.resumes_present < s.resumes_total && !running && (
        <p className="mt-3 flex items-start gap-2 rounded-lg bg-surface-2 px-3 py-2 text-xs text-ink-2">
          <AlertTriangle className="mt-px h-3.5 w-3.5 shrink-0 text-warning" aria-hidden />
          {s.resumes_present} of {s.resumes_total} resumes in place. Forms whose resume is missing are still filled; attach the resume yourself before submitting.
        </p>
      )}
      {(run.error || stop.error) && <p className="mt-2 text-xs text-critical">{((run.error || stop.error) as Error).message}</p>}
      {(running || s.ready_to_submit > 0) && <SecurityCodes />}
    </div>
  );
}

/** Codes Greenhouse & co. email you to finish an application. Read live from your inbox, never saved; you paste them. */
function SecurityCodes() {
  const q = useQuery({ queryKey: ["security-codes"], queryFn: api.securityCodes, refetchInterval: 15_000 });
  const codes = q.data?.codes ?? [];
  if (!codes.length) return null;
  return (
    <div className="mt-3 rounded-lg border border-line p-3">
      <p className="text-xs font-medium text-ink">Security codes from your inbox (last hour)</p>
      <p className="text-xs text-ink-3">Each works only in its own form: match the company and job to the tab's name, paste it there, then press Submit. A few wrong tries lock the form; press Fill again for a new code.</p>
      <ul className="mt-2 divide-y divide-line">
        {codes.map((c) => (
          <li key={c.company + c.code} className="flex items-center gap-3 py-1.5">
            <span className="min-w-0 flex-1">
              <span className="block text-sm font-medium text-ink">{c.company}</span>
              {c.title && <span className="block text-xs text-ink-2">{c.title}</span>}
            </span>
            <code className="tabular select-all rounded bg-accent-soft px-2 py-0.5 font-mono text-sm text-ink">{c.code}</code>
            <button
              type="button"
              className="text-xs text-accent hover:underline"
              onClick={() => navigator.clipboard?.writeText(c.code)}
            >
              Copy
            </button>
            <span className="w-16 text-right text-xs text-ink-3">{relTime(c.received_at)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
