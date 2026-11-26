import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { CheckCircle2, MessageCircleQuestion, Pencil, Search } from "lucide-react";
import { api, type Question } from "../api";
import { Button, Card, EmptyState, ErrorBox, Loading, PageHeader } from "../components";
import { cx, relTime } from "../lib";
import { useInvalidateAll } from "./ApplicationDrawer";

const fieldCls =
  "w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink placeholder:text-ink-3 focus:border-accent focus:outline-none";

function AnswerForm({ q, onDone }: { q: Question; onDone?: () => void }) {
  const invalidate = useInvalidateAll();
  const [value, setValue] = useState(q.answer ?? "");
  const [result, setResult] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api.answer(q.id, value),
    onSuccess: (r) => {
      const n = r.resumed_application_ids.length;
      setResult(n ? `Saved. ${n} application${n === 1 ? "" : "s"} back in the queue.` : "Saved.");
      invalidate();
      onDone?.();
    },
  });
  const hasOptions = !!q.options?.length;
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (value.trim()) m.mutate();
      }}
      className="mt-3"
    >
      {hasOptions ? (
        <div className="flex flex-wrap gap-2">
          {q.options!.map((o) => (
            <button
              type="button"
              key={o}
              onClick={() => setValue(o)}
              className={cx(
                "rounded-lg border px-3 py-1.5 text-sm transition",
                value === o ? "border-accent bg-accent-soft text-accent-ink" : "border-line bg-surface text-ink-2 hover:text-ink",
              )}
            >
              {o}
            </button>
          ))}
        </div>
      ) : (
        <textarea
          value={value}
          onChange={(e) => setValue(e.target.value)}
          rows={q.field_type === "textarea" ? 4 : 2}
          placeholder="Your answer. Rough notes are fine for open-ended questions; the app polishes them per company."
          className={fieldCls}
        />
      )}
      <div className="mt-2 flex items-center gap-3">
        <Button type="submit" size="sm" variant="primary" disabled={!value.trim() || m.isPending}>
          Save answer
        </Button>
        {result && <span className="text-xs text-good-ink">{result}</span>}
        {m.error && <span className="text-xs text-critical">{(m.error as Error).message}</span>}
      </div>
    </form>
  );
}

function Answered({ q }: { q: Question }) {
  const [editing, setEditing] = useState(false);
  return (
    <li className="py-3">
      <div className="flex items-start gap-3">
        <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-good" aria-hidden />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-ink">{q.text}</p>
          {!editing && <p className="mt-1 text-sm whitespace-pre-line text-ink-2">{q.answer}</p>}
          <p className="mt-1 text-xs text-ink-3">
            Answered {relTime(q.answered_at)} · reused {q.times_used} time{q.times_used === 1 ? "" : "s"}
          </p>
          {editing && <AnswerForm q={q} onDone={() => setEditing(false)} />}
        </div>
        {!editing && (
          <Button size="sm" variant="ghost" onClick={() => setEditing(true)} aria-label="Edit answer">
            <Pencil className="h-3.5 w-3.5" /> Edit
          </Button>
        )}
      </div>
    </li>
  );
}

export default function Questions() {
  const [search, setSearch] = useState("");
  const pending = useQuery({ queryKey: ["questions", "pending"], queryFn: () => api.questions("pending") });
  const answered = useQuery({ queryKey: ["questions", "answered"], queryFn: () => api.questions("answered") });

  if (pending.isLoading) return <Loading />;
  if (pending.error) return <ErrorBox error={pending.error} />;
  const term = search.trim().toLowerCase();
  const answeredList = (answered.data ?? []).filter(
    (q) => !term || q.text.toLowerCase().includes(term) || (q.answer ?? "").toLowerCase().includes(term),
  );

  return (
    <>
      <PageHeader
        title="Questions"
        subtitle="When a form asks something you haven't answered before, the application pauses and the question lands here. Answer once; it's reused forever."
      />
      <Card title={`New questions · ${pending.data!.length}`}>
        {pending.data!.length === 0 ? (
          <EmptyState icon={MessageCircleQuestion} title="No new questions">Every question seen so far has an answer.</EmptyState>
        ) : (
          <ul className="divide-y divide-line">
            {pending.data!.map((q) => (
              <li key={q.id} className="py-4 first:pt-0">
                <p className="font-medium text-ink">{q.text}</p>
                <p className="mt-1 text-xs text-ink-3">
                  Seen {relTime(q.created_at)} · {q.waiting_applications} application{q.waiting_applications === 1 ? "" : "s"} waiting
                  {q.companies.length > 0 && ` · ${q.companies.join(", ")}`}
                </p>
                <AnswerForm q={q} />
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card
        className="mt-4"
        title={`Answer bank · ${answered.data?.length ?? 0}`}
        action={
          <label className="relative w-56">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-ink-3" aria-hidden />
            <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search answers" className={cx(fieldCls, "py-1.5 pl-8 text-xs")} />
          </label>
        }
      >
        {answeredList.length === 0 ? (
          <p className="py-4 text-center text-sm text-ink-3">{term ? "No answers match." : "Saved answers will appear here."}</p>
        ) : (
          <ul className="divide-y divide-line">{answeredList.map((q) => <Answered key={q.id} q={q} />)}</ul>
        )}
      </Card>
    </>
  );
}
