import { useEffect, useState } from "react";
import { NavLink, Route, Routes } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Briefcase, Hand, Inbox as InboxIcon, LayoutDashboard, MessageCircleQuestion, Moon, Radar, Sun, UserRound } from "lucide-react";
import { api } from "./api";
import { cx } from "./lib";
import Overview from "./pages/Overview";
import Applications from "./pages/Applications";
import Jobs from "./pages/Jobs";
import Inbox from "./pages/Inbox";
import NeedsYou from "./pages/NeedsYou";
import Questions from "./pages/Questions";
import Profile from "./pages/Profile";

type Theme = "light" | "dark" | null;

function readTheme(): Theme {
  try {
    const t = localStorage.getItem("theme");
    return t === "light" || t === "dark" ? t : null;
  } catch {
    return null;
  }
}

function useTheme() {
  const [theme, setTheme] = useState<Theme>(readTheme);
  useEffect(() => {
    const root = document.documentElement;
    if (theme) root.setAttribute("data-theme", theme);
    else root.removeAttribute("data-theme");
    try {
      if (theme) localStorage.setItem("theme", theme);
      else localStorage.removeItem("theme");
    } catch {
      /* storage blocked: theme just won't persist */
    }
  }, [theme]);
  const isDark = theme === "dark" || (theme === null && window.matchMedia("(prefers-color-scheme: dark)").matches);
  return { isDark, toggle: () => setTheme(isDark ? "light" : "dark") };
}

export default function App() {
  const { data: stats } = useQuery({ queryKey: ["stats"], queryFn: () => api.stats() });
  const { data: mail } = useQuery({ queryKey: ["mail-status"], queryFn: api.mailStatus });
  const { isDark, toggle } = useTheme();

  const nav = [
    { to: "/", label: "Overview", icon: LayoutDashboard, end: true },
    { to: "/needs-you", label: "Needs you", icon: Hand, badge: stats?.needs_you },
    { to: "/jobs", label: "Jobs found", icon: Radar },
    { to: "/applications", label: "Applications", icon: Briefcase },
    { to: "/questions", label: "Questions", icon: MessageCircleQuestion, badge: stats?.pending_questions },
    { to: "/inbox", label: "Inbox", icon: InboxIcon, badge: mail?.unmatched },
    { to: "/profile", label: "Profile", icon: UserRound },
  ];

  return (
    <div className="min-h-screen md:flex">
      <aside className="border-b border-line bg-surface md:sticky md:top-0 md:flex md:h-screen md:w-60 md:shrink-0 md:flex-col md:border-r md:border-b-0">
        <div className="flex items-center justify-between px-4 py-4 md:px-5 md:py-6">
          <div className="flex items-center gap-2.5">
            <div className="grid h-8 w-8 place-items-center rounded-lg bg-accent text-white">
              <Briefcase className="h-4 w-4" aria-hidden />
            </div>
            <div className="leading-tight">
              <p className="text-sm font-semibold text-ink">Job Applications</p>
              <p className="text-xs text-ink-3">Running on your Mac</p>
            </div>
          </div>
          <button onClick={toggle} className="rounded-lg p-2 text-ink-2 hover:bg-surface-2 md:hidden" aria-label="Toggle theme">
            {isDark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </button>
        </div>
        <nav className="flex gap-1 overflow-x-auto px-3 pb-3 md:flex-1 md:flex-col md:overflow-visible md:pb-0">
          {nav.map(({ to, label, icon: Icon, end, badge }) => (
            <NavLink
              key={to}
              to={to}
              end={end}
              className={({ isActive }) =>
                cx(
                  "flex shrink-0 items-center gap-2.5 rounded-lg px-3 py-2 text-sm whitespace-nowrap transition",
                  isActive ? "bg-accent-soft font-medium text-accent-ink" : "text-ink-2 hover:bg-surface-2 hover:text-ink",
                )
              }
            >
              <Icon className="h-4 w-4" aria-hidden />
              <span className="flex-1">{label}</span>
              {!!badge && (
                <span className="tabular rounded-full bg-warning/20 px-1.5 py-px text-[11px] font-semibold text-ink">
                  {badge}
                </span>
              )}
            </NavLink>
          ))}
        </nav>
        <div className="hidden border-t border-line p-3 md:block">
          <button
            onClick={toggle}
            className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-sm text-ink-2 hover:bg-surface-2 hover:text-ink"
          >
            {isDark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            {isDark ? "Light mode" : "Dark mode"}
          </button>
        </div>
      </aside>
      <main className="min-w-0 flex-1 px-4 py-6 md:px-8 md:py-8">
        <div className="mx-auto max-w-6xl">
          <Routes>
            <Route path="/" element={<Overview />} />
            <Route path="/needs-you" element={<NeedsYou />} />
            <Route path="/jobs" element={<Jobs />} />
            <Route path="/applications" element={<Applications />} />
            <Route path="/questions" element={<Questions />} />
            <Route path="/inbox" element={<Inbox />} />
            <Route path="/profile" element={<Profile />} />
            <Route path="*" element={<Overview />} />
          </Routes>
        </div>
      </main>
    </div>
  );
}
