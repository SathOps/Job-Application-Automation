import { useState, type ReactNode } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  CircleDashed,
  Hand,
  Loader2,
  Send,
  Star,
  XCircle,
  type LucideIcon,
} from "lucide-react";
import type { AppStatus } from "./api";
import { STATUS_META, cx, type Tone } from "./lib";

const TONE_ICON: Record<Tone, LucideIcon> = {
  neutral: CircleDashed,
  accent: Send,
  good: CheckCircle2,
  warning: Hand,
  serious: AlertTriangle,
  critical: XCircle,
};

const TONE_COLOR: Record<Tone, string> = {
  neutral: "text-ink-3",
  accent: "text-accent",
  good: "text-good",
  warning: "text-warning",
  serious: "text-serious",
  critical: "text-critical",
};

/** Status always carries icon + label, never colour alone. */
export function StatusBadge({ status, size = "sm" }: { status: AppStatus; size?: "sm" | "md" }) {
  const meta = STATUS_META[status];
  const Icon = TONE_ICON[meta.tone];
  return (
    <span
      title={meta.hint}
      className={cx(
        "inline-flex items-center gap-1.5 rounded-full border border-line bg-surface-2 font-medium whitespace-nowrap text-ink",
        size === "sm" ? "px-2 py-0.5 text-xs" : "px-2.5 py-1 text-sm",
      )}
    >
      <Icon className={cx(TONE_COLOR[meta.tone], size === "sm" ? "h-3.5 w-3.5" : "h-4 w-4")} aria-hidden />
      {meta.label}
    </span>
  );
}

export function DreamStar({ className }: { className?: string }) {
  return (
    <span title="Dream company: always waits for your review" className={cx("inline-flex", className)}>
      <Star className="h-3.5 w-3.5 fill-dream text-dream" aria-label="Dream company" />
    </span>
  );
}

export function Card({ title, action, children, className }: {
  title?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={cx("card min-w-0 p-5", className)}>
      {(title || action) && (
        <header className="mb-4 flex items-center justify-between gap-3">
          {title && <h2 className="text-sm font-semibold text-ink">{title}</h2>}
          {action}
        </header>
      )}
      {children}
    </section>
  );
}

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-ink">{title}</h1>
        {subtitle && <p className="mt-1 text-sm text-ink-2">{subtitle}</p>}
      </div>
      {actions}
    </div>
  );
}

export function StatTile({ label, value, sub, onClick, emphasis }: {
  label: string;
  value: ReactNode;
  sub?: ReactNode;
  onClick?: () => void;
  emphasis?: boolean;
}) {
  const Comp = onClick ? "button" : "div";
  return (
    <Comp
      onClick={onClick}
      className={cx(
        "card flex flex-col items-start p-4 text-left",
        onClick && "transition hover:border-line-strong",
        emphasis && "ring-1 ring-warning/60",
      )}
    >
      <span className="text-xs font-medium text-ink-2">{label}</span>
      <span className="tabular mt-1.5 text-[28px] leading-none font-semibold tracking-tight text-ink">{value}</span>
      {sub && <span className="mt-2 text-xs text-ink-3">{sub}</span>}
    </Comp>
  );
}

/** Horizontal bars for a single series: one colour, every bar direct-labelled with its count. */
export function BarList({ rows, empty = "Nothing yet", onSelect }: {
  rows: { key: string; label: ReactNode; count: number; hint?: string }[];
  empty?: string;
  onSelect?: (key: string) => void;
}) {
  const [hover, setHover] = useState<string | null>(null);
  const max = Math.max(1, ...rows.map((r) => r.count));
  const total = rows.reduce((a, r) => a + r.count, 0);
  if (rows.length === 0 || total === 0) return <p className="py-6 text-center text-sm text-ink-3">{empty}</p>;
  return (
    <ul className="space-y-2.5">
      {rows.map((r) => {
        const pct = total ? Math.round((r.count / total) * 100) : 0;
        const Row = onSelect ? "button" : "div";
        return (
          <li key={r.key}>
            <Row
              onClick={onSelect ? () => onSelect(r.key) : undefined}
              onMouseEnter={() => setHover(r.key)}
              onMouseLeave={() => setHover(null)}
              title={r.hint}
              className={cx("group block w-full text-left", onSelect && "cursor-pointer")}
            >
              <div className="mb-1 flex items-baseline justify-between gap-3 text-[13px]">
                <span className="truncate text-ink-2 group-hover:text-ink">{r.label}</span>
                <span className="tabular shrink-0 text-ink">
                  {r.count}
                  <span className={cx("ml-1.5 text-ink-3 transition-opacity", hover === r.key ? "opacity-100" : "opacity-0")}>
                    {pct}%
                  </span>
                </span>
              </div>
              <div className="h-2 w-full rounded-full bg-surface-2">
                <div
                  className="h-2 rounded-full bg-[var(--series-1)] transition-[width] duration-500"
                  style={{ width: `${r.count === 0 ? 0 : Math.max(2, (r.count / max) * 100)}%` }}
                />
              </div>
            </Row>
          </li>
        );
      })}
    </ul>
  );
}

export function EmptyState({ icon: Icon, title, children }: { icon: LucideIcon; title: string; children?: ReactNode }) {
  return (
    <div className="flex flex-col items-center px-6 py-12 text-center">
      <div className="mb-3 rounded-full bg-surface-2 p-3">
        <Icon className="h-5 w-5 text-ink-3" aria-hidden />
      </div>
      <p className="text-sm font-medium text-ink">{title}</p>
      {children && <div className="mt-1 max-w-md text-sm text-ink-2">{children}</div>}
    </div>
  );
}

export function Loading({ label = "Loading" }: { label?: string }) {
  return (
    <div className="flex items-center justify-center gap-2 py-16 text-sm text-ink-3">
      <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> {label}…
    </div>
  );
}

export function ErrorBox({ error }: { error: unknown }) {
  const msg = error instanceof Error ? error.message : String(error);
  return (
    <div className="card flex items-start gap-3 border-critical/40 p-4 text-sm">
      <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-critical" aria-hidden />
      <div>
        <p className="font-medium text-ink">Couldn't reach the app's backend</p>
        <p className="mt-0.5 text-ink-2">{msg}. Is it running? Start it with <code>./run.sh</code>.</p>
      </div>
    </div>
  );
}

export function Button({ children, variant = "secondary", size = "md", className, ...props }:
  React.ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "secondary" | "ghost" | "danger"; size?: "sm" | "md" }) {
  return (
    <button
      {...props}
      className={cx(
        "inline-flex items-center justify-center gap-1.5 rounded-lg font-medium transition disabled:cursor-not-allowed disabled:opacity-50",
        size === "sm" ? "px-2.5 py-1 text-xs" : "px-3.5 py-2 text-sm",
        variant === "primary" && "bg-accent text-white hover:brightness-110",
        variant === "secondary" && "border border-line bg-surface text-ink hover:bg-surface-2",
        variant === "ghost" && "text-ink-2 hover:bg-surface-2 hover:text-ink",
        variant === "danger" && "border border-line bg-surface text-critical hover:bg-surface-2",
        className,
      )}
    >
      {children}
    </button>
  );
}
