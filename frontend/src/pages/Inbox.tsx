import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BellRing, CalendarClock, CheckCircle2, ClipboardList, ExternalLink, Gift, Inbox as InboxIcon, Link2, Loader2, MailX, RefreshCw, X, type LucideIcon } from "lucide-react";
import { api, type MailItem } from "../api";
import { Button, Card, EmptyState, ErrorBox, Loading, PageHeader, StatusBadge } from "../components";
import { cx, fullDate, relTime } from "../lib";
import ApplicationDrawer from "./ApplicationDrawer";

const KIND: Record<MailItem["kind"], { icon: LucideIcon; cls: string }> = {
  offer: { icon: Gift, cls: "text-good" },
  interview: { icon: CalendarClock, cls: "text-good" },
  assessment: { icon: ClipboardList, cls: "text-accent" },
  rejected: { icon: MailX, cls: "text-critical" },
  received: { icon: CheckCircle2, cls: "text-ink-3" },
  other: { icon: InboxIcon, cls: "text-ink-3" },
};

function Setup({ address }: { address: string | null }) {
  return (
    <Card title="Connect Gmail (one-time, about 2 minutes)" className="mb-4 border-warning/50">
      <ol className="list-decimal space-y-2 pl-5 text-sm text-ink-2">
        <li>Make sure <strong className="text-ink">2-Step Verification</strong> is on for {address ?? "your Google account"} (Google Account → Security).</li>
        <li>Open <a className="text-accent-ink underline" href="https://myaccount.google.com/apppasswords" target="_blank" rel="noreferrer">myaccount.google.com/apppasswords</a>,
          name it "Job Applications" and click Create. Google shows a 16-letter password.</li>
        <li>Open the <code className="rounded bg-surface-2 px-1">.env</code> file in the project folder and paste it after <code className="rounded bg-surface-2 px-1">GMAIL_APP_PASSWORD=</code>. Don't share it with anyone, including in chat.</li>
        <li>Restart the app (<code className="rounded bg-surface-2 px-1">./run.sh</code>). It then checks your inbox every 30 minutes.</li>
      </ol>
      <p className="mt-3 text-xs text-ink-3">
        The app opens your inbox read-only: it never sends, deletes, moves or marks anything as read, and it never sends your emails to the AI.
        The same password is used to email you notifications (to yourself) about interviews, assessments and offers. You can remove it any time at the same Google page.
      </p>
    </Card>
  );
}

function LinkPicker({ item, onDone }: { item: MailItem; onDone: () => void }) {
  const apps = useQuery({ queryKey: ["applications", "for-link"], queryFn: () => api.applications({ sort: "updated", limit: 300 }) });
  const [choice, setChoice] = useState("");
  const link = useMutation({ mutationFn: () => api.mailLink(item.id, Number(choice)), onSuccess: onDone });
  const ignore = useMutation({ mutationFn: () => api.mailIgnore(item.id), onSuccess: onDone });
  return (
    <div className="mt-2 flex flex-wrap items-center gap-2">
      <select value={choice} onChange={(e) => setChoice(e.target.value)} aria-label="Application this email is about"
              className="min-w-0 flex-1 rounded-lg border border-line bg-surface px-2 py-1.5 text-xs text-ink focus:border-accent focus:outline-none">
        <option value="">Which application is this about?</option>
        {(apps.data?.items ?? []).map((a) => <option key={a.id} value={a.id}>{a.job.company} — {a.job.title}</option>)}
      </select>
      <Button size="sm" variant="primary" disabled={!choice || link.isPending} onClick={() => link.mutate()}>Link</Button>
      <Button size="sm" variant="ghost" disabled={ignore.isPending} onClick={() => ignore.mutate()}>Not about my applications</Button>
    </div>
  );
}

export default function Inbox() {
  const qc = useQueryClient();
  const [openId, setOpenId] = useState<number | null>(null);
  const [params] = useSearchParams();  // a notification opens /inbox?kind=assessment
  const [kind, setKind] = useState<MailItem["kind"] | null>((params.get("kind") as MailItem["kind"]) || null);
  const st = useQuery({ queryKey: ["mail-status"], queryFn: api.mailStatus, refetchInterval: (q) => (q.state.data?.checking ? 2000 : 30_000) });
  const list = useQuery({ queryKey: ["mail-emails"], queryFn: () => api.mailEmails() });
  const refresh = () => ["mail-status", "mail-emails", "stats", "applications", "application"].forEach((k) => qc.invalidateQueries({ queryKey: [k] }));
  const check = useMutation({ mutationFn: api.mailCheck, onSuccess: () => setTimeout(refresh, 500), onError: refresh });
  const test = useMutation({ mutationFn: api.testNotification });
  if (st.data?.checking === false && check.isSuccess) {
    // a check that just finished: pull in its results
    setTimeout(refresh, 0);
    check.reset();
  }

  if (st.isLoading) return <Loading />;
  if (st.error) return <ErrorBox error={st.error} />;
  const s = st.data!;
  const items = (list.data ?? []).filter((m) => !m.ignored);
  const unmatched = items.filter((m) => !m.application_id);
  const matched = items.filter((m) => m.application_id && (!kind || m.kind === kind));
  const counts = s.counts;

  return (
    <>
      <PageHeader
        title="Inbox"
        subtitle={s.configured ? `Reading ${s.address} (read-only) to keep your applications up to date.` : "Connect Gmail so interviews, rejections and offers update your applications automatically."}
        actions={s.configured ? (
          <div className="flex gap-2">
            <Button size="sm" disabled={test.isPending} onClick={() => test.mutate()}><BellRing className="h-3.5 w-3.5" /> Test notification</Button>
            <Button size="sm" variant="primary" disabled={s.checking || check.isPending} onClick={() => check.mutate()}>
              {s.checking ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />} {s.checking ? "Checking…" : "Check now"}
            </Button>
          </div>
        ) : undefined}
      />
      {!s.configured && <Setup address={s.address} />}
      {test.data && (
        <p className={cx("mb-3 text-sm", test.data.error ? "text-critical" : "text-good-ink")}>
          {test.data.error ? `Notification problem: ${test.data.error}` : test.data.sent ? `Sent (${test.data.channels}).` : "Notifications are off in your settings."}
        </p>
      )}
      {s.last_error?.error && (
        <p className="card mb-4 border-critical/40 p-3 text-sm text-ink">
          Last check failed {relTime(s.last_error.at)}: <span className="text-ink-2">{s.last_error.error}</span>
          {/authenticat|credentials|login/i.test(s.last_error.error) && " (check the app password in .env and restart the app)"}
        </p>
      )}

      {s.configured && (
        <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-5">
          {(["received", "assessment", "interview", "offer", "rejected"] as const).map((k) => {
            const Icon = KIND[k].icon;
            return (
              <button
                key={k}
                type="button"
                onClick={() => setKind(kind === k ? null : k)}
                aria-pressed={kind === k}
                className={cx("card p-3 text-left transition hover:border-accent/60",
                  kind === k && "border-accent ring-1 ring-accent/40")}
              >
                <p className="flex items-center gap-1.5 text-xs text-ink-2"><Icon className={cx("h-3.5 w-3.5", KIND[k].cls)} aria-hidden />
                  {{ received: "Confirmations", assessment: "Assessments", interview: "Interviews", offer: "Offers", rejected: "Rejections" }[k]}</p>
                <p className="tabular mt-1 text-2xl font-semibold text-ink">{counts[k] ?? 0}</p>
              </button>
            );
          })}
        </div>
      )}
      {s.configured && s.last_result && (
        <p className="mb-4 text-xs text-ink-3">
          Last checked {relTime(s.last_result.checked_at)}: {s.last_result.job_emails} new job emails, {s.last_result.updated} application{s.last_result.updated === 1 ? "" : "s"} updated
          {s.last_result.added ? `, ${s.last_result.added} added from emails about applications you made outside the app` : ""}.
          Checks every 30 minutes while the app runs.
        </p>
      )}

      {unmatched.length > 0 && (
        <Card title={`Couldn't tell which company · ${unmatched.length}`} className="mb-4">
          <p className="mb-1 text-xs text-ink-3">These emails don't say which company they're from. Link each one, or dismiss it.</p>
          <ul className="divide-y divide-line">
            {unmatched.map((m) => <EmailRow key={m.id} m={m} onOpen={setOpenId}><LinkPicker item={m} onDone={refresh} /></EmailRow>)}
          </ul>
        </Card>
      )}

      <Card
        title={kind ? `${{ received: "Confirmations", assessment: "Assessments", interview: "Interviews", offer: "Offers", rejected: "Rejections", other: "Other" }[kind]} · ${matched.length}` : "Job emails"}
        action={kind ? (
          <button type="button" onClick={() => setKind(null)} className="inline-flex items-center gap-1 text-xs text-ink-3 hover:text-ink">
            <X className="h-3.5 w-3.5" /> Show all
          </button>
        ) : undefined}
      >
        {list.isLoading ? <Loading /> : matched.length === 0 ? (
          <EmptyState icon={InboxIcon} title={kind ? "None of these yet" : s.configured ? "No job emails matched yet" : "Not connected yet"}>
            {s.configured ? "Confirmations, interview invites, tests, rejections and offers show up here, linked to their application." : "Follow the steps above."}
          </EmptyState>
        ) : (
          <ul className="divide-y divide-line">{matched.map((m) => <EmailRow key={m.id} m={m} onOpen={setOpenId} onChange={refresh} />)}</ul>
        )}
      </Card>
      <ApplicationDrawer id={openId} onClose={() => setOpenId(null)} />
    </>
  );
}

function EmailRow({ m, onOpen, onChange, children }: { m: MailItem; onOpen: (id: number) => void; onChange?: () => void; children?: React.ReactNode }) {
  const Icon = KIND[m.kind].icon;
  const notMine = useMutation({ mutationFn: () => api.mailIgnore(m.id), onSuccess: onChange });
  return (
    <li className="py-3">
      <div className="flex items-start gap-3">
        <Icon className={cx("mt-0.5 h-4 w-4 shrink-0", KIND[m.kind].cls)} aria-label={m.label} />
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-medium text-ink">{m.subject || "(no subject)"}</p>
          <p className="truncate text-xs text-ink-3">{m.label} · {m.sender} · <span title={fullDate(m.received_at)}>{relTime(m.received_at)}</span></p>
          {m.application ? (
            <button onClick={() => onOpen(m.application_id!)} className="mt-1 inline-flex items-center gap-2 text-xs text-ink-2 hover:text-ink">
              {m.application.company} — {m.application.title} <StatusBadge status={m.application.status} />
              {m.application.added_from_email ? <span className="text-accent-ink">added from this email</span>
                : m.applied && <span className="text-good-ink">updated from this email</span>}
            </button>
          ) : (
            <p className="mt-1 line-clamp-2 text-xs text-ink-2">{m.snippet}</p>
          )}
          {m.kind === "assessment" && <DueTimer m={m} />}
          <EmailActions m={m} />
          {m.application?.added_from_email && onChange && (
            <Button size="sm" variant="ghost" className="ml-2" disabled={notMine.isPending} onClick={() => notMine.mutate()}
                    title="Removes the application the app added from this email">Not mine</Button>
          )}
          {children}
        </div>
      </div>
    </li>
  );
}


/** "Open in Gmail" for every email; "Find links" pulls the test / interview / meeting links out of it (read live). */
function EmailActions({ m }: { m: MailItem }) {
  const [show, setShow] = useState(false);
  const links = useQuery({ queryKey: ["mail-links", m.id], queryFn: () => api.mailLinks(m.id), enabled: show, staleTime: 5 * 60_000 });
  const wantsLinks = m.kind === "assessment" || m.kind === "interview" || m.kind === "offer";
  return (
    <div className="mt-1.5">
      <div className="flex flex-wrap items-center gap-3 text-xs">
        {m.gmail_url && (
          <a href={m.gmail_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-accent-ink hover:underline">
            <ExternalLink className="h-3 w-3" aria-hidden /> Open in Gmail
          </a>
        )}
        <button type="button" onClick={() => setShow((v) => !v)}
                className={cx("inline-flex items-center gap-1 hover:underline", wantsLinks ? "text-accent-ink" : "text-ink-3")}>
          <Link2 className="h-3 w-3" aria-hidden /> {show ? "Hide links" : wantsLinks ? "Find the links" : "Links"}
        </button>
      </div>
      {show && (
        <div className="mt-2 rounded-lg border border-line p-2">
          {links.isLoading ? (
            <p className="flex items-center gap-1.5 text-xs text-ink-3"><Loader2 className="h-3 w-3 animate-spin" /> Reading the email…</p>
          ) : links.data?.error ? (
            <p className="text-xs text-critical">{links.data.error}</p>
          ) : !links.data?.links.length ? (
            <p className="text-xs text-ink-3">No links in this email. Open it in Gmail instead.</p>
          ) : (
            <ul className="space-y-1">
              {links.data.links.map((l) => (
                <li key={l.url} className="flex min-w-0 items-center gap-2 text-xs">
                  {l.action && <span className="shrink-0 rounded bg-accent-soft px-1.5 py-0.5 text-[10px] font-medium text-accent-ink">Action</span>}
                  <a href={l.url} target="_blank" rel="noreferrer" className="min-w-0 truncate text-ink hover:text-accent-ink hover:underline" title={l.url}>
                    {l.text || l.url}
                  </a>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}


/** Live countdown to an assessment's deadline (from the email). Amber under a day, red under 6 hours. */
function DueTimer({ m }: { m: MailItem }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 60_000);
    return () => clearInterval(t);
  }, []);
  if (!m.due_at) {
    return <p className="mt-1.5 text-xs text-ink-3">No deadline in the email: open it to check, and do it soon.</p>;
  }
  const due = new Date(m.due_at.endsWith("Z") ? m.due_at : `${m.due_at}Z`).getTime();
  const left = due - now;
  const abs = Math.abs(left);
  const d = Math.floor(abs / 86_400_000), h = Math.floor((abs % 86_400_000) / 3_600_000), min = Math.floor((abs % 3_600_000) / 60_000);
  const span = d ? `${d}d ${h}h` : h ? `${h}h ${min}m` : `${min}m`;
  const tone = left < 0 ? "border-critical/50 bg-critical/10 text-critical"
    : left < 6 * 3_600_000 ? "border-critical/50 bg-critical/10 text-critical"
    : left < 86_400_000 ? "border-warning/50 bg-warning/10 text-warning" : "border-line bg-surface-2 text-ink-2";
  return (
    <p className="mt-1.5 flex flex-wrap items-center gap-2 text-xs">
      <span className={cx("inline-flex items-center gap-1 rounded-full border px-2 py-0.5 font-medium tabular", tone)}>
        {left < 0 ? `Overdue by ${span}` : `Due in ${span}`}
      </span>
      <span className="text-ink-3">{new Date(due).toLocaleString(undefined, { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" })}</span>
    </p>
  );
}
