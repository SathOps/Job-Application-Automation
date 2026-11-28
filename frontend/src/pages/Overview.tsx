import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ArrowRight, Inbox } from "lucide-react";
import { api } from "../api";
import { BarList, Card, DreamStar, EmptyState, ErrorBox, Loading, PageHeader, StatTile, StatusBadge } from "../components";
import { PerDayChart } from "../charts";
import { FinderBar } from "../finder";
import { ApplierBar } from "../applier";
import { FAMILY_LABEL, STATUS_META, STATUS_ORDER, greeting, relTime } from "../lib";
import ApplicationDrawer from "./ApplicationDrawer";

export default function Overview() {
  const navigate = useNavigate();
  const [openId, setOpenId] = useState<number | null>(null);
  const stats = useQuery({ queryKey: ["stats"], queryFn: () => api.stats() });
  const profile = useQuery({ queryKey: ["profile"], queryFn: api.profile });
  const recent = useQuery({ queryKey: ["applications", "recent"], queryFn: () => api.applications({ limit: 8 }) });

  if (stats.isLoading) return <Loading />;
  if (stats.error) return <ErrorBox error={stats.error} />;
  const s = stats.data!;
  const blockers = profile.data?.readiness.filter((r) => r.level === "blocker") ?? [];
  const sentLast7 = s.per_day.slice(-7).reduce((a, d) => a + d.count, 0);

  return (
    <>
      <PageHeader
        title={`${greeting()}, ${profile.data?.preferred_name ?? ""}`.replace(/, $/, "")}
        subtitle={
          s.needs_you > 0
            ? `${s.needs_you} application${s.needs_you === 1 ? "" : "s"} waiting on you.`
            : "Nothing is waiting on you right now."
        }
      />

      {blockers.map((b) => (
        <button
          key={b.title}
          onClick={() => navigate("/profile")}
          className="card mb-6 flex w-full items-start gap-3 border-warning/50 p-4 text-left transition hover:border-warning"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden />
          <div className="min-w-0 flex-1 text-sm">
            <p className="font-medium text-ink">Before applying starts: {b.title}</p>
            <p className="mt-0.5 truncate text-ink-2">{b.detail}</p>
          </div>
          <ArrowRight className="mt-0.5 h-4 w-4 shrink-0 text-ink-3" aria-hidden />
        </button>
      ))}

      <div className="mb-4 grid gap-3 2xl:grid-cols-2">
        <FinderBar />
        <ApplierBar />
      </div>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <StatTile label="Not sent yet" value={s.total_applications - s.submitted_total}
                  sub={`${s.by_status.queued ?? 0} lined up · ${s.jobs_found} jobs found`} onClick={() => navigate("/applications?status=queued")} />
        <StatTile
          label="Needs you"
          value={s.needs_you}
          sub={s.pending_questions ? `${s.pending_questions} new question${s.pending_questions === 1 ? "" : "s"}` : "All clear"}
          onClick={() => navigate("/needs-you")}
          emphasis={s.needs_you > 0}
        />
        <StatTile label="Applied" value={s.submitted_total} sub={`Sent to companies · ${sentLast7} in the last 7 days`} />
        <StatTile
          label="Response rate"
          value={s.response_rate === null ? "—" : `${Math.round(s.response_rate * 100)}%`}
          sub={`${s.responses} of ${s.submitted_total} applied heard back`}
        />
        <StatTile label="Interviews · Offers" value={`${s.interviews} · ${s.offers}`} sub="From your inbox" />
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <Card title="Applied per day · last 30 days" className="lg:col-span-2">
          {s.submitted_total === 0 ? (
            <EmptyState icon={Inbox} title="No applications sent yet">
              The chart fills in once the applier starts submitting.
            </EmptyState>
          ) : (
            <PerDayChart data={s.per_day} />
          )}
        </Card>
        <Card title="Pipeline">
          <BarList
            rows={STATUS_ORDER.filter((k) => s.by_status[k] > 0).map((k) => ({
              key: k,
              label: STATUS_META[k].label,
              count: s.by_status[k],
              hint: STATUS_META[k].hint,
            }))}
            onSelect={(k) => navigate(`/applications?status=${k}`)}
          />
        </Card>
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <Card title="By role family">
          <BarList
            rows={s.by_family.map((f, i) => ({ key: f.key, label: `${i + 1}. ${f.label}`, count: f.count }))}
            onSelect={(k) => navigate(`/applications?family=${k}`)}
          />
        </Card>
        <Card title="By source">
          <BarList rows={s.by_source} onSelect={(k) => navigate(`/applications?source=${k}`)} />
        </Card>
        <Card
          title="Recent activity"
          action={
            <button onClick={() => navigate("/applications")} className="text-xs font-medium text-accent-ink hover:underline">
              View all
            </button>
          }
        >
          {recent.data?.items.length ? (
            <ul className="-mx-2 divide-y divide-line">
              {recent.data.items.map((a) => (
                <li key={a.id}>
                  <button
                    onClick={() => setOpenId(a.id)}
                    className="flex w-full items-center gap-3 rounded-lg px-2 py-2 text-left hover:bg-surface-2"
                  >
                    <div className="min-w-0 flex-1">
                      <p className="flex items-center gap-1.5 truncate text-sm font-medium text-ink">
                        {a.job.company} {a.is_dream && <DreamStar />}
                      </p>
                      <p className="truncate text-xs text-ink-3">
                        {FAMILY_LABEL[a.role_family ?? ""] ?? a.job.title} · {relTime(a.updated_at)}
                      </p>
                    </div>
                    <StatusBadge status={a.status} />
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="py-6 text-center text-sm text-ink-3">No activity yet</p>
          )}
        </Card>
      </div>
      <ApplicationDrawer id={openId} onClose={() => setOpenId(null)} />
    </>
  );
}
