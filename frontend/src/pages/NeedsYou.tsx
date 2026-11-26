import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import { CheckCircle2, ExternalLink, MessageCircleQuestion, PartyPopper } from "lucide-react";
import { api, type Application, type AppStatus } from "../api";
import { Button, Card, DreamStar, EmptyState, ErrorBox, Loading, PageHeader } from "../components";
import { FAMILY_LABEL, SOURCE_LABEL, relTime } from "../lib";
import ApplicationDrawer, { useInvalidateAll } from "./ApplicationDrawer";
import { ExtensionQueue } from "../extension";

function Row({ a, onOpen, children }: { a: Application; onOpen: () => void; children: ReactNode }) {
  return (
    <li className="flex flex-wrap items-center gap-3 py-3">
      <button onClick={onOpen} className="min-w-0 flex-1 text-left">
        <p className="flex items-center gap-1.5 truncate text-sm font-medium text-ink hover:underline">
          {a.job.company} {a.is_dream && <DreamStar />}
        </p>
        <p className="truncate text-xs text-ink-3">
          {a.job.title} · {FAMILY_LABEL[a.role_family ?? ""] ?? "—"} · {SOURCE_LABEL[a.job.source] ?? a.job.source} · waiting {relTime(a.updated_at).replace(" ago", "")}
        </p>
      </button>
      <div className="flex shrink-0 flex-wrap gap-2">{children}</div>
    </li>
  );
}

export default function NeedsYou() {
  const invalidate = useInvalidateAll();
  const [openId, setOpenId] = useState<number | null>(null);
  const queue = useQuery({ queryKey: ["queue"], queryFn: api.queue });
  const questions = useQuery({ queryKey: ["questions", "pending"], queryFn: () => api.questions("pending") });
  const refill = useMutation({ mutationFn: (id: number) => api.refill(id), onSuccess: invalidate });
  const move = useMutation({
    mutationFn: ({ id, status, msg }: { id: number; status: AppStatus; msg: string }) => api.setStatus(id, status, msg),
    onSuccess: invalidate,
  });

  if (queue.isLoading) return <Loading />;
  if (queue.error) return <ErrorBox error={queue.error} />;
  const items = queue.data!;
  const review = items.filter((a) => a.status === "needs_review");
  const submit = items.filter((a) => a.status === "ready_to_submit");
  const paused = items.filter((a) => a.status === "needs_input");
  const nQ = questions.data?.length ?? 0;
  const busy = move.isPending;

  if (items.length === 0 && nQ === 0) {
    return (
      <>
        <PageHeader title="Needs you" />
        <div className="card">
          <EmptyState icon={PartyPopper} title="Nothing else is waiting on you">
            Filled forms waiting for you to submit and new questions show up here.
          </EmptyState>
        </div>
        <div className="mt-4"><ExtensionQueue onOpen={setOpenId} /></div>
        <ApplicationDrawer id={openId} onClose={() => setOpenId(null)} />
      </>
    );
  }

  return (
    <>
      <PageHeader title="Needs you" subtitle="Everything the app won't do without you." />
      <div className="space-y-4">
        {nQ > 0 && (
          <Link to="/questions" className="card flex items-center gap-3 border-warning/50 p-4 transition hover:border-warning">
            <MessageCircleQuestion className="h-5 w-5 text-warning" aria-hidden />
            <div className="flex-1">
              <p className="text-sm font-medium text-ink">Answer {nQ} new question{nQ === 1 ? "" : "s"}</p>
              <p className="text-xs text-ink-2">Each answer is saved and reused on every future form. {paused.length} application{paused.length === 1 ? " is" : "s are"} paused until then.</p>
            </div>
            <span className="text-sm font-medium text-accent-ink">Answer →</span>
          </Link>
        )}

        <ExtensionQueue onOpen={setOpenId} />

        <Card title={`Ready for you to submit · ${submit.length}`}>
          <p className="-mt-2 mb-2 text-xs text-ink-3">Filled in Chrome by the app, never submitted. Check each tab and press Submit there: while the Chrome window is open the app notices and marks it for you. Closed a tab before submitting? Use Fill again.</p>
          {submit.length === 0 ? <p className="py-3 text-sm text-ink-3">None right now.</p> : (
            <ul className="divide-y divide-line">
              {submit.map((a) => (
                <Row key={a.id} a={a} onOpen={() => setOpenId(a.id)}>
                  <a href={a.job.url} target="_blank" rel="noreferrer"
                     className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-surface px-2.5 py-1 text-xs font-medium text-ink hover:bg-surface-2">
                    <ExternalLink className="h-3.5 w-3.5" /> Open
                  </a>
                  <Button size="sm" variant="primary" disabled={busy}
                          onClick={() => move.mutate({ id: a.id, status: "submitted", msg: "You submitted it on the site" })}>
                    <CheckCircle2 className="h-3.5 w-3.5" /> I submitted it
                  </Button>
                  <Button size="sm" disabled={refill.isPending} onClick={() => refill.mutate(a.id)}>Fill again</Button>
                  <Button size="sm" variant="ghost" disabled={busy}
                          onClick={() => move.mutate({ id: a.id, status: "withdrawn", msg: "Skipped from the dashboard" })}>
                    Skip
                  </Button>
                </Row>
              ))}
            </ul>
          )}
        </Card>

        <Card title={`Apply yourself · ${review.length}`}>
          <p className="-mt-2 mb-2 text-xs text-ink-3">Sites the app can't fill yet (Workday, SmartRecruiters…). Open the posting, apply yourself, then mark it.</p>
          {review.length === 0 ? <p className="py-3 text-sm text-ink-3">None right now.</p> : (
            <ul className="divide-y divide-line">
              {review.map((a) => (
                <Row key={a.id} a={a} onOpen={() => setOpenId(a.id)}>
                  <a href={a.job.url} target="_blank" rel="noreferrer"
                     className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-surface px-2.5 py-1 text-xs font-medium text-ink hover:bg-surface-2">
                    <ExternalLink className="h-3.5 w-3.5" /> Open
                  </a>
                  <Button size="sm" variant="primary" disabled={busy}
                          onClick={() => move.mutate({ id: a.id, status: "submitted", msg: "You applied on the site" })}>
                    <CheckCircle2 className="h-3.5 w-3.5" /> I applied
                  </Button>
                  <Button size="sm" variant="ghost" disabled={busy}
                          onClick={() => move.mutate({ id: a.id, status: "withdrawn", msg: "Skipped from the dashboard" })}>
                    Skip
                  </Button>
                </Row>
              ))}
            </ul>
          )}
        </Card>

        <Card title={`Paused on new questions · ${paused.length}`}>
          <p className="-mt-2 mb-2 text-xs text-ink-3">These continue automatically once you've answered their questions.</p>
          {paused.length === 0 ? <p className="py-3 text-sm text-ink-3">None right now.</p> : (
            <ul className="divide-y divide-line">
              {paused.map((a) => (
                <Row key={a.id} a={a} onOpen={() => setOpenId(a.id)}>
                  <Link to="/questions"
                        className="inline-flex items-center rounded-lg border border-line bg-surface px-2.5 py-1 text-xs font-medium text-ink hover:bg-surface-2">
                    Answer questions
                  </Link>
                </Row>
              ))}
            </ul>
          )}
        </Card>
      </div>
      <ApplicationDrawer id={openId} onClose={() => setOpenId(null)} />
    </>
  );
}
