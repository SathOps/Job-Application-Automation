import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { CheckCircle2, ChevronDown, ExternalLink, Puzzle } from "lucide-react";
import { api, type AppStatus } from "./api";
import { Button, Card, DreamStar } from "./components";
import { FAMILY_LABEL, SOURCE_LABEL, cx, parseUtc, relTime } from "./lib";
import { useInvalidateAll } from "./pages/ApplicationDrawer";

function SetupSteps({ dir }: { dir: string }) {
  return (
    <ol className="mt-2 list-decimal space-y-1.5 pl-5 text-sm text-ink-2">
      <li>In Chrome, open <code className="rounded bg-surface-2 px-1">chrome://extensions</code> and switch on <strong className="text-ink">Developer mode</strong> (top right).</li>
      <li>Click <strong className="text-ink">Load unpacked</strong> and choose this folder: <code className="rounded bg-surface-2 px-1 break-all">{dir}</code></li>
      <li>Pin it (puzzle-piece icon → pin). Keep this app running while you apply.</li>
    </ol>
  );
}

/** Jobs you apply to in your own Chrome with the extension's Fill button (LinkedIn, Internshala, Workday, …). */
export function ExtensionQueue({ onOpen }: { onOpen: (id: number) => void }) {
  const invalidate = useInvalidateAll();
  const [showSetup, setShowSetup] = useState(false);
  const st = useQuery({ queryKey: ["assist-status"], queryFn: api.assistStatus, refetchInterval: 15_000 });
  const apps = useQuery({ queryKey: ["applications", "queued-ext"], queryFn: () => api.applications({ status: ["queued"], sort: "priority", limit: 500 }) });
  const move = useMutation({
    mutationFn: ({ id, status, msg }: { id: number; status: AppStatus; msg: string }) => api.setStatus(id, status, msg),
    onSuccess: invalidate,
  });
  const s = st.data;
  const items = (apps.data?.items ?? []).filter((a) => a.fill_method === "extension");
  const connected = !!s?.last_seen && Date.now() - parseUtc(s.last_seen).getTime() < 14 * 86400_000;
  const limits = s?.limits ?? {};
  const today = s?.today ?? {};
  const sites = Object.keys({ ...limits, ...(s?.waiting ?? {}) }).filter((k) => (s?.waiting ?? {})[k] || today[k]);

  return (
    <Card
      title={`Apply with the Chrome extension · ${items.length}`}
      action={
        <span className={cx("inline-flex items-center gap-1.5 text-xs", connected ? "text-good-ink" : "text-ink-3")}>
          <Puzzle className="h-3.5 w-3.5" aria-hidden />
          {connected ? `Extension connected · used ${relTime(s!.last_seen)}` : "Extension not set up yet"}
        </span>
      }
    >
      <p className="-mt-2 mb-3 text-xs text-ink-3">
        Sites where you're logged in (LinkedIn, Internshala, Wellfound, Unstop, Naukri) and sites that need an account
        (Workday, SmartRecruiters). Open the job in your Chrome, click the extension's <strong>Fill this page</strong>, check it,
        press Submit on the site, then <strong>I submitted it</strong> in the extension. The app never touches your accounts.
      </p>

      {s && !connected && (
        <div className="mb-3 rounded-lg border border-warning/50 bg-surface-2 p-3">
          <p className="text-sm font-medium text-ink">One-time setup (about a minute)</p>
          <SetupSteps dir={s.extension_dir} />
        </div>
      )}
      {s && connected && (
        <button onClick={() => setShowSetup((v) => !v)} className="mb-2 inline-flex items-center gap-1 text-xs text-ink-3 hover:text-ink">
          <ChevronDown className={cx("h-3.5 w-3.5 transition", showSetup && "rotate-180")} /> How to install it again
        </button>
      )}
      {showSetup && s && <div className="mb-3"><SetupSteps dir={s.extension_dir} /></div>}

      {sites.length > 0 && (
        <div className="mb-3 flex flex-wrap gap-1.5">
          {sites.map((k) => (
            <span key={k} className="rounded-md border border-line bg-surface-2 px-2 py-0.5 text-xs text-ink-2"
                  title="Submitted today / your daily limit for this site · waiting">
              {SOURCE_LABEL[k] ?? k}: <span className="tabular text-ink">{today[k] ?? 0}/{limits[k] || "∞"}</span> today
              {(s?.waiting ?? {})[k] ? ` · ${(s?.waiting ?? {})[k]} waiting` : ""}
            </span>
          ))}
        </div>
      )}

      {items.length === 0 ? (
        <p className="py-3 text-sm text-ink-3">Nothing waiting. Job-board matches show up here after a search.</p>
      ) : (
        <ul className="divide-y divide-line">
          {items.slice(0, 20).map((a) => {
            const full = limits[a.job.source] && (today[a.job.source] ?? 0) >= limits[a.job.source];
            return (
              <li key={a.id} className="flex flex-wrap items-center gap-3 py-3">
                <button onClick={() => onOpen(a.id)} className="min-w-0 flex-1 text-left">
                  <p className="flex items-center gap-1.5 truncate text-sm font-medium text-ink hover:underline">
                    {a.job.company} {a.is_dream && <DreamStar />}
                  </p>
                  <p className="truncate text-xs text-ink-3">
                    {a.job.title} · {FAMILY_LABEL[a.role_family ?? ""] ?? "—"} · {SOURCE_LABEL[a.job.source] ?? a.job.source}
                    {a.job.location ? ` · ${a.job.location}` : ""}
                  </p>
                </button>
                <div className="flex shrink-0 flex-wrap gap-2">
                  <a href={a.job.url} target="_blank" rel="noreferrer"
                     title={full ? "You've reached today's limit for this site" : "Opens in a new tab: then click the extension's Fill this page"}
                     className={cx("inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium",
                       full ? "border-line text-ink-3" : "border-accent bg-accent text-white hover:brightness-110")}>
                    <ExternalLink className="h-3.5 w-3.5" /> Open
                  </a>
                  <Button size="sm" disabled={move.isPending}
                          onClick={() => move.mutate({ id: a.id, status: "submitted", msg: "You applied on the site" })}>
                    <CheckCircle2 className="h-3.5 w-3.5" /> I applied
                  </Button>
                  <Button size="sm" variant="ghost" disabled={move.isPending}
                          onClick={() => move.mutate({ id: a.id, status: "withdrawn", msg: "Skipped from the dashboard" })}>
                    Skip
                  </Button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
      {items.length > 20 && <p className="pt-2 text-xs text-ink-3">Showing the best 20 of {items.length}. The extension's "Open next job" goes through them in order.</p>}
    </Card>
  );
}
