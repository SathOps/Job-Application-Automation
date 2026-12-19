import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Loader2, Radar, Sparkles } from "lucide-react";
import { api } from "./api";
import { Button } from "./components";
import { cx, parseUtc, relTime } from "./lib";

function until(iso: string | null): string {
  if (!iso) return "";
  const mins = Math.round((parseUtc(iso).getTime() - Date.now()) / 60000);
  if (mins <= 1) return "any minute";
  if (mins < 60) return `in ${mins}m`;
  return `in ${Math.round(mins / 60)}h`;
}

export function useFinderStatus() {
  const qc = useQueryClient();
  return useQuery({
    queryKey: ["discovery-status"],
    queryFn: async () => {
      const s = await api.discoveryStatus();
      if (!s.running) {
        // a run just finished: refresh everything it may have changed
        for (const k of ["stats", "applications", "jobs", "queue", "runs"]) qc.invalidateQueries({ queryKey: [k] });
      }
      return s;
    },
    refetchInterval: (q) => (q.state.data?.running ? 2000 : 30_000),
  });
}

/** "Find jobs now" button with live progress, last-run summary and AI status. */
export function FinderBar({ compact = false }: { compact?: boolean }) {
  const qc = useQueryClient();
  const status = useFinderStatus();
  const start = useMutation({
    mutationFn: api.runDiscovery,
    onSettled: () => qc.invalidateQueries({ queryKey: ["discovery-status"] }),
  });
  const s = status.data;
  const running = s?.running || start.isPending;
  const last = s?.last;

  return (
    <div className={cx("card flex flex-wrap items-center gap-x-4 gap-y-2 p-4", compact && "p-3")}>
      <div className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-accent-soft">
        {running ? <Loader2 className="h-4 w-4 animate-spin text-accent" aria-hidden /> : <Radar className="h-4 w-4 text-accent" aria-hidden />}
      </div>
      <div className="min-w-0 flex-1 text-sm">
        {running ? (
          <>
            <p className="font-medium text-ink">Looking for jobs…</p>
            <p className="line-clamp-2 text-xs text-ink-2">{s?.current?.progress ?? "Starting…"}</p>
          </>
        ) : last ? (
          <>
            <p className="font-medium text-ink">
              Last search {relTime(last.finished_at ?? last.started_at)}:{" "}
              <span className="tabular">{last.jobs_new}</span> new jobs, <span className="tabular">{last.jobs_matched}</span> matched,{" "}
              <span className="tabular">{last.apps_queued}</span> queued
              {last.status === "failed" && <span className="text-critical"> · failed</span>}
            </p>
            <p className="line-clamp-2 text-xs text-ink-3">
              {s!.companies} company career sites · next search {until(s!.next_run_at)} · every {s!.interval_hours}h while the app is open
              {s!.quick_minutes && ` · sites it applies to itself: every ${s!.quick_minutes < 120 ? `${Math.round(s!.quick_minutes)} min` : `${Math.round(s!.quick_minutes / 60)}h`}`}
            </p>
          </>
        ) : (
          <>
            <p className="font-medium text-ink">No job search yet</p>
            <p className="text-xs text-ink-3">{s ? `${s.companies} company career sites ready to check.` : ""}</p>
          </>
        )}
      </div>
      {s && !compact && (
        <span
          className="inline-flex items-center gap-1.5 rounded-full border border-line bg-surface-2 px-2.5 py-1 text-xs text-ink-2"
          title={s.ai_configured ? "Gemini free tier requests used today (resets at midnight US Pacific)" : "Add GEMINI_API_KEY to .env for AI matching"}
        >
          {s.ai_configured ? (
            <>
              <Sparkles className="h-3.5 w-3.5 text-accent" aria-hidden />
              Gemini · <span className="tabular">{s.ai_requests_today}/{s.ai_daily_limit}</span> today
              {s.ai_exhausted_today && " · quota used up"}
            </>
          ) : (
            <>
              <AlertTriangle className="h-3.5 w-3.5 text-warning" aria-hidden /> Keyword matching (no Gemini key)
            </>
          )}
        </span>
      )}
      <Button variant="primary" size="sm" disabled={running} onClick={() => start.mutate()}>
        {running ? "Searching…" : "Find jobs now"}
      </Button>
      {start.error && <p className="w-full text-xs text-critical">{(start.error as Error).message}</p>}
    </div>
  );
}
