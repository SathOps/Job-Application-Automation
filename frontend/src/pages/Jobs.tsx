import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ExternalLink, Radar, Search, X } from "lucide-react";
import { api, type JobRow, type JobStatus } from "../api";
import { Button, DreamStar, EmptyState, ErrorBox, Loading, PageHeader } from "../components";
import { FinderBar } from "../finder";
import { FAMILY_LABEL, SOURCE_LABEL, cx, fullDate, relTime } from "../lib";
import ApplicationDrawer from "./ApplicationDrawer";

const TABS: { key: JobStatus; label: string; hint: string }[] = [
  { key: "matched", label: "Matched", hint: "Good fits not queued yet. The best ones are queued automatically after each search." },
  { key: "applied", label: "Queued", hint: "Jobs that have an application." },
  { key: "new", label: "Waiting for AI", hint: "Passed the filters; scored on the next search (e.g. after Gemini's daily quota resets)." },
  { key: "skipped", label: "Skipped", hint: "Filtered out, with the reason." },
];

function Score({ value }: { value: number | null }) {
  if (value === null) return <span className="text-ink-3">—</span>;
  const pct = Math.round(value * 100);
  return (
    <span className="inline-flex items-center gap-2">
      <span className="h-1.5 w-12 overflow-hidden rounded-full bg-surface-2" aria-hidden>
        <span className="block h-full rounded-full bg-[var(--series-1)]" style={{ width: `${pct}%` }} />
      </span>
      <span className="tabular text-ink">{pct}%</span>
    </span>
  );
}

function JobDrawer({ id, onClose, onOpenApp }: { id: number | null; onClose: () => void; onOpenApp: (id: number) => void }) {
  const q = useQuery({ queryKey: ["jobs", "detail", id], queryFn: () => api.job(id!), enabled: id !== null });
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    if (id === null) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && closeRef.current();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [id]);
  if (id === null) return null;
  const j = q.data;
  return (
    <div className="fixed inset-0 z-50 flex justify-end" role="dialog" aria-modal="true">
      <button className="absolute inset-0 bg-black/30" onClick={onClose} aria-label="Close" />
      <div className="relative flex h-full w-full max-w-xl flex-col overflow-y-auto border-l border-line bg-surface shadow-2xl">
        <div className="sticky top-0 z-10 flex items-center justify-between border-b border-line bg-surface px-5 py-3">
          <p className="text-xs font-medium text-ink-3">Job #{id}</p>
          <button onClick={onClose} className="rounded-lg p-1.5 text-ink-2 hover:bg-surface-2" aria-label="Close"><X className="h-4 w-4" /></button>
        </div>
        {q.isLoading && <Loading />}
        {q.error && <div className="p-5"><ErrorBox error={q.error} /></div>}
        {j && (
          <div className="space-y-5 p-5">
            <div>
              <p className="flex items-center gap-2 text-lg font-semibold text-ink">{j.company} {j.is_dream && <DreamStar />}</p>
              <p className="text-sm text-ink-2">{j.title}</p>
              <a href={j.url} target="_blank" rel="noreferrer" className="mt-2 inline-flex items-center gap-1 text-sm font-medium text-accent-ink hover:underline">
                Open job posting <ExternalLink className="h-3.5 w-3.5" />
              </a>
            </div>
            <dl className="grid grid-cols-2 gap-x-4 gap-y-3 text-sm">
              {[
                ["Role family", FAMILY_LABEL[j.role_family ?? ""] ?? "—"],
                ["Match", j.match_score === null ? "Not scored yet" : `${Math.round(j.match_score * 100)}%`],
                ["Location", j.location ?? "—"],
                ["Type", j.job_type === "internship" ? "Internship" : j.job_type === "full_time" ? "Full-time" : "—"],
                ["Pay", j.compensation ?? "Not listed"],
                ["Source", SOURCE_LABEL[j.source] ?? j.source],
                ["Posted", j.posted_at ? fullDate(j.posted_at) : "—"],
                ["Found", relTime(j.discovered_at)],
              ].map(([k, v]) => (
                <div key={k}><dt className="text-xs text-ink-3">{k}</dt><dd className="mt-0.5 text-ink">{v}</dd></div>
              ))}
            </dl>
            {(j.match_reason || j.skip_reason) && (
              <div className="rounded-lg bg-surface-2 px-3 py-2.5 text-sm">
                {j.skip_reason && <p className="text-ink"><span className="font-medium">Skipped:</span> {j.skip_reason}</p>}
                {j.match_reason && <p className="text-ink-2">{j.match_reason}</p>}
              </div>
            )}
            {j.application_id && (
              <Button size="sm" onClick={() => onOpenApp(j.application_id!)}>View application</Button>
            )}
            <section>
              <h3 className="mb-2 text-xs font-semibold tracking-wide text-ink-3 uppercase">Description</h3>
              <p className="text-sm leading-relaxed whitespace-pre-line text-ink-2">
                {j.description || "Not stored for skipped jobs. Open the posting to read it."}
              </p>
            </section>
          </div>
        )}
      </div>
    </div>
  );
}

function RecentRuns() {
  const [open, setOpen] = useState(false);
  const runs = useQuery({ queryKey: ["runs"], queryFn: () => api.runs(10), enabled: open });
  return (
    <div className="card mt-4">
      <button onClick={() => setOpen((v) => !v)} className="flex w-full items-center justify-between px-5 py-3.5 text-sm font-semibold text-ink">
        Recent searches
        <ChevronDown className={cx("h-4 w-4 text-ink-3 transition", open && "rotate-180")} aria-hidden />
      </button>
      {open && (
        <div className="overflow-x-auto border-t border-line">
          <table className="w-full min-w-[640px] text-sm">
            <thead>
              <tr className="text-left text-xs text-ink-3">
                <th className="px-5 py-2 font-medium">Started</th>
                <th className="px-3 py-2 text-right font-medium">Sites</th>
                <th className="px-3 py-2 text-right font-medium">New jobs</th>
                <th className="px-3 py-2 text-right font-medium">Matched</th>
                <th className="px-3 py-2 text-right font-medium">Queued</th>
                <th className="px-3 py-2 font-medium">Matching</th>
                <th className="px-5 py-2 font-medium">Problems</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {(runs.data ?? []).map((r) => (
                <tr key={r.id} className="align-top">
                  <td className="px-5 py-2.5 whitespace-nowrap text-ink">{fullDate(r.started_at)}<span className="block text-xs text-ink-3">{r.trigger} · {r.status}</span></td>
                  <td className="tabular px-3 py-2.5 text-right">{r.companies_checked}</td>
                  <td className="tabular px-3 py-2.5 text-right">{r.jobs_new}</td>
                  <td className="tabular px-3 py-2.5 text-right">{r.jobs_matched}</td>
                  <td className="tabular px-3 py-2.5 text-right">{r.apps_queued}</td>
                  <td className="px-3 py-2.5 text-ink-2">{r.matcher ?? "—"}{r.ai_requests ? ` · ${r.ai_requests} AI calls` : ""}</td>
                  <td className="px-5 py-2.5 text-xs text-ink-2">
                    {r.errors?.length ? (
                      <details><summary className="cursor-pointer">{r.errors.length} problem{r.errors.length === 1 ? "" : "s"}</summary>
                        <ul className="mt-1 list-disc space-y-0.5 pl-4">{r.errors.map((e, i) => <li key={i}>{e}</li>)}</ul></details>
                    ) : "None"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {runs.data?.length === 0 && <p className="px-5 py-4 text-sm text-ink-3">No searches yet.</p>}
        </div>
      )}
    </div>
  );
}

export default function Jobs() {
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const tab = (params.get("tab") as JobStatus) || "matched";
  const q = params.get("q") ?? "";
  const family = params.get("family") ?? "";
  const [openJob, setOpenJob] = useState<number | null>(null);
  const [openApp, setOpenApp] = useState<number | null>(null);
  const set = (k: string, v: string) => {
    const n = new URLSearchParams(params);
    if (v) n.set(k, v);
    else n.delete(k);
    setParams(n, { replace: true });
  };
  const jobs = useQuery({
    queryKey: ["jobs", tab, q, family],
    queryFn: () => api.jobs({ status: tab, q: q || undefined, family: family || undefined, limit: 300 }),
    placeholderData: keepPreviousData,
  });
  const refresh = () => ["jobs", "stats", "applications", "queue", "discovery-status"].forEach((k) => qc.invalidateQueries({ queryKey: [k] }));
  const queue = useMutation({ mutationFn: (id: number) => api.queueJob(id), onSuccess: refresh });
  const skip = useMutation({ mutationFn: (id: number) => api.skipJob(id), onSuccess: refresh });
  const counts = jobs.data?.counts;
  const items = jobs.data?.items ?? [];

  const actions = (j: JobRow) => {
    if (j.status === "matched") {
      return (
        <div className="flex justify-end gap-1.5" onClick={(e) => e.stopPropagation()}>
          <Button size="sm" variant="primary" disabled={queue.isPending} onClick={() => queue.mutate(j.id)}>Queue</Button>
          <Button size="sm" variant="ghost" disabled={skip.isPending} onClick={() => skip.mutate(j.id)}>Skip</Button>
        </div>
      );
    }
    if (j.status === "applied" && j.application_id) {
      return <div className="flex justify-end" onClick={(e) => e.stopPropagation()}>
        <Button size="sm" onClick={() => setOpenApp(j.application_id!)}>Application</Button>
      </div>;
    }
    return null;
  };

  return (
    <>
      <PageHeader title="Jobs" subtitle="Everything the job finder has seen, and why each job was kept or skipped." />
      <FinderBar />

      <div className="mt-5 mb-3 flex flex-wrap items-center gap-1 border-b border-line">
        {TABS.map((t) => (
          <button
            key={t.key}
            title={t.hint}
            onClick={() => set("tab", t.key === "matched" ? "" : t.key)}
            className={cx(
              "-mb-px border-b-2 px-3 py-2 text-sm transition",
              tab === t.key ? "border-accent font-medium text-ink" : "border-transparent text-ink-2 hover:text-ink",
            )}
          >
            {t.label}
            {counts && <span className="tabular ml-1.5 text-xs text-ink-3">{counts[t.key]}</span>}
          </button>
        ))}
      </div>

      <div className="mb-4 flex flex-wrap gap-2">
        <label className="relative min-w-56 flex-1">
          <Search className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-ink-3" aria-hidden />
          <input value={q} onChange={(e) => set("q", e.target.value)} placeholder={tab === "skipped" ? "Search company, role or skip reason" : "Search company, role or location"}
                 className="w-full rounded-lg border border-line bg-surface py-2 pr-3 pl-9 text-sm text-ink placeholder:text-ink-3 focus:border-accent focus:outline-none" />
        </label>
        {tab !== "skipped" && tab !== "new" && (
          <select value={family} onChange={(e) => set("family", e.target.value)} aria-label="Role family"
                  className="rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink focus:border-accent focus:outline-none">
            <option value="">All role families</option>
            {Object.entries(FAMILY_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        )}
      </div>

      {jobs.isLoading ? <Loading /> : jobs.error ? <ErrorBox error={jobs.error} /> : items.length === 0 ? (
        <div className="card">
          <EmptyState icon={Radar} title={q || family ? "No jobs match these filters" : `No ${TABS.find((t) => t.key === tab)!.label.toLowerCase()} jobs`}>
            {tab === "matched" && !q && "Matches appear here after a search. Press Find jobs now."}
          </EmptyState>
        </div>
      ) : (
        <div className="card overflow-x-auto">
          <table className="w-full min-w-[820px] text-sm">
            <thead>
              <tr className="border-b border-line text-left text-xs text-ink-3">
                <th className="px-4 py-3 font-medium">Company & role</th>
                <th className="px-3 py-3 font-medium">{tab === "skipped" ? "Why skipped" : "Family"}</th>
                <th className="px-3 py-3 font-medium">Location</th>
                {tab !== "skipped" && <th className="px-3 py-3 font-medium">Match</th>}
                <th className="px-3 py-3 font-medium">Found</th>
                <th className="px-4 py-3" />
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {items.map((j) => (
                <tr key={j.id} onClick={() => setOpenJob(j.id)} className="cursor-pointer align-top hover:bg-surface-2">
                  <td className="max-w-80 px-4 py-3">
                    <p className="flex items-center gap-1.5 truncate font-medium text-ink">{j.company} {j.is_dream && <DreamStar />}</p>
                    <p className="truncate text-xs text-ink-3">{j.title}{j.job_type === "internship" ? " · Internship" : ""}</p>
                    {tab !== "skipped" && j.match_reason && <p className="mt-1 line-clamp-2 text-xs text-ink-2">{j.match_reason}</p>}
                  </td>
                  <td className="max-w-64 px-3 py-3 text-ink-2">
                    {tab === "skipped" ? j.skip_reason : FAMILY_LABEL[j.role_family ?? ""] ?? "—"}
                  </td>
                  <td className="max-w-48 truncate px-3 py-3 text-ink-2">{j.location || "—"}</td>
                  {tab !== "skipped" && <td className="px-3 py-3 whitespace-nowrap"><Score value={j.match_score} /></td>}
                  <td className="px-3 py-3 whitespace-nowrap text-ink-3">{relTime(j.discovered_at)}</td>
                  <td className="px-4 py-3">{actions(j)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {jobs.data!.total > items.length && (
            <p className="border-t border-line px-4 py-2.5 text-xs text-ink-3">Showing {items.length} of {jobs.data!.total}. Search to narrow it down.</p>
          )}
        </div>
      )}
      {(queue.error || skip.error) && <p className="mt-2 text-sm text-critical">{((queue.error || skip.error) as Error).message}</p>}
      <RecentRuns />
      <JobDrawer id={openJob} onClose={() => setOpenJob(null)} onOpenApp={(id) => { setOpenJob(null); setOpenApp(id); }} />
      <ApplicationDrawer id={openApp} onClose={() => setOpenApp(null)} />
    </>
  );
}
