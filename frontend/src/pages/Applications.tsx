import { useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Briefcase, Search, X } from "lucide-react";
import { api, type AppStatus } from "../api";
import { DreamStar, EmptyState, ErrorBox, Loading, PageHeader, StatusBadge } from "../components";
import { FAMILY_LABEL, SOURCE_LABEL, STATUS_META, STATUS_ORDER, cx, relTime } from "../lib";
import ApplicationDrawer from "./ApplicationDrawer";
import { ApplierBar } from "../applier";

const selectCls =
  "rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink focus:border-accent focus:outline-none";

export default function Applications() {
  const [params, setParams] = useSearchParams();
  const [openId, setOpenId] = useState<number | null>(null);
  const status = params.getAll("status") as AppStatus[];
  const family = params.get("family") ?? "";
  const source = params.get("source") ?? "";
  const q = params.get("q") ?? "";
  const sort = (params.get("sort") as "updated" | "submitted" | "company" | "score") ?? "updated";

  const set = (key: string, value: string | string[] | null) => {
    const next = new URLSearchParams(params);
    next.delete(key);
    if (Array.isArray(value)) value.forEach((v) => next.append(key, v));
    else if (value) next.set(key, value);
    setParams(next, { replace: true });
  };
  const toggleStatus = (s: AppStatus) => set("status", status.includes(s) ? status.filter((x) => x !== s) : [...status, s]);

  const query = useQuery({
    queryKey: ["applications", { status, family, source, q, sort }],
    queryFn: () => api.applications({ status, family: family || undefined, source: source || undefined, q: q || undefined, sort, limit: 500 }),
    placeholderData: keepPreviousData,
  });
  const stats = useQuery({ queryKey: ["stats"], queryFn: () => api.stats() });
  const sources = useMemo(() => stats.data?.by_source ?? [], [stats.data]);
  const filtered = status.length > 0 || family || source || q;

  return (
    <>
      <PageHeader title="Applications" subtitle={query.data ? `${query.data.total} application${query.data.total === 1 ? "" : "s"} · both ones you've applied to and ones lined up for the app to fill in` : undefined} />

      <div className="mb-4"><ApplierBar /></div>

      <div className="mb-3 flex flex-wrap gap-2">
        <label className="relative min-w-56 flex-1">
          <Search className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-ink-3" aria-hidden />
          <input
            value={q}
            onChange={(e) => set("q", e.target.value)}
            placeholder="Search company, role or location"
            className="w-full rounded-lg border border-line bg-surface py-2 pr-3 pl-9 text-sm text-ink placeholder:text-ink-3 focus:border-accent focus:outline-none"
          />
        </label>
        <select value={family} onChange={(e) => set("family", e.target.value)} className={selectCls} aria-label="Role family">
          <option value="">All role families</option>
          {Object.entries(FAMILY_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <select value={source} onChange={(e) => set("source", e.target.value)} className={selectCls} aria-label="Source">
          <option value="">All sources</option>
          {sources.map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}
        </select>
        <select value={sort} onChange={(e) => set("sort", e.target.value)} className={selectCls} aria-label="Sort">
          <option value="updated">Recently updated</option>
          <option value="submitted">Recently submitted</option>
          <option value="score">Best match</option>
          <option value="company">Company A–Z</option>
        </select>
      </div>

      <div className="mb-4 flex flex-wrap items-center gap-1.5">
        {STATUS_ORDER.map((s) => (
          <button
            key={s}
            onClick={() => toggleStatus(s)}
            className={cx(
              "rounded-full border px-2.5 py-1 text-xs font-medium transition",
              status.includes(s) ? "border-accent bg-accent-soft text-accent-ink" : "border-line bg-surface text-ink-2 hover:text-ink",
            )}
          >
            {STATUS_META[s].label}
            {stats.data && <span className="tabular ml-1 text-ink-3">{stats.data.by_status[s]}</span>}
          </button>
        ))}
        {filtered && (
          <button onClick={() => setParams({}, { replace: true })} className="ml-1 inline-flex items-center gap-1 text-xs text-ink-2 hover:text-ink">
            <X className="h-3.5 w-3.5" /> Clear filters
          </button>
        )}
      </div>

      {query.isLoading ? (
        <Loading />
      ) : query.error ? (
        <ErrorBox error={query.error} />
      ) : query.data!.items.length === 0 ? (
        <div className="card">
          <EmptyState icon={Briefcase} title={filtered ? "No applications match these filters" : "No applications yet"}>
            {filtered ? "Try clearing a filter." : "They'll show up here once the job finder and applier are running (Phases 2 and 3)."}
          </EmptyState>
        </div>
      ) : (
        <div className="card overflow-x-auto">
          <table className="w-full min-w-[760px] text-sm">
            <thead>
              <tr className="border-b border-line text-left text-xs text-ink-3">
                <th className="px-4 py-3 font-medium">Company & role</th>
                <th className="px-3 py-3 font-medium">Family</th>
                <th className="px-3 py-3 font-medium">Source</th>
                <th className="px-3 py-3 font-medium">Status</th>
                <th className="px-3 py-3 text-right font-medium">Match</th>
                <th className="px-4 py-3 text-right font-medium">Updated</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {query.data!.items.map((a) => (
                <tr key={a.id} onClick={() => setOpenId(a.id)} className="cursor-pointer hover:bg-surface-2">
                  <td className="max-w-72 px-4 py-3">
                    <p className="flex items-center gap-1.5 truncate font-medium text-ink">{a.job.company} {a.is_dream && <DreamStar />}</p>
                    <p className="truncate text-xs text-ink-3">{a.job.title}{a.job.location ? ` · ${a.job.location}` : ""}</p>
                  </td>
                  <td className="px-3 py-3 whitespace-nowrap text-ink-2">{FAMILY_LABEL[a.role_family ?? ""] ?? "—"}</td>
                  <td className="px-3 py-3 whitespace-nowrap text-ink-2">{SOURCE_LABEL[a.job.source] ?? a.job.source}</td>
                  <td className="px-3 py-3"><StatusBadge status={a.status} /></td>
                  <td className="tabular px-3 py-3 text-right text-ink-2">{a.job.match_score === null ? "—" : `${Math.round(a.job.match_score * 100)}%`}</td>
                  <td className="px-4 py-3 text-right whitespace-nowrap text-ink-3">{relTime(a.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <ApplicationDrawer id={openId} onClose={() => setOpenId(null)} />
    </>
  );
}
