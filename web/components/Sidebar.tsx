"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { Bot, ClipboardCheck, Database, LayoutDashboard, Package } from "lucide-react";
import { getOverview, getStatus, type Status } from "@/lib/api";

const NAV = [
  { href: "/", label: "Overview", icon: LayoutDashboard },
  { href: "/copilot", label: "Copilot", icon: Bot },
  { href: "/approvals", label: "Approvals", icon: ClipboardCheck },
];

export default function Sidebar() {
  const pathname = usePathname();
  const [status, setStatus] = useState<Status | null>(null);
  const [pending, setPending] = useState(0);
  const [offline, setOffline] = useState(false);

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const [s, o] = await Promise.all([getStatus(), getOverview()]);
        if (!alive) return;
        setStatus(s);
        setPending(o.kpis.pending_proposals);
        setOffline(false);
      } catch {
        if (alive) setOffline(true);
      }
    };
    load();
    const timer = setInterval(load, 15000);
    window.addEventListener("proposals-changed", load);
    return () => {
      alive = false;
      clearInterval(timer);
      window.removeEventListener("proposals-changed", load);
    };
  }, []);

  return (
    <aside className="sticky top-0 z-20 flex h-14 w-full shrink-0 items-center bg-slate-900 text-slate-300 md:h-screen md:w-60 md:flex-col md:items-stretch">
      <div className="flex shrink-0 items-center gap-2.5 px-4 md:px-5 md:py-5">
        <div className="grid h-8 w-8 place-items-center rounded-lg bg-indigo-500 text-white">
          <Package size={18} />
        </div>
        <div className="hidden sm:block">
          <p className="text-sm font-semibold text-white">Supply Chain</p>
          <p className="text-xs text-slate-400">Copilot</p>
        </div>
      </div>

      <nav className="flex flex-1 gap-1 px-1 md:mt-2 md:flex-none md:flex-col md:px-3">
        {NAV.map(({ href, label, icon: Icon }) => {
          const active = href === "/" ? pathname === "/" : pathname.startsWith(href);
          return (
            <Link
              key={href}
              href={href}
              className={`flex items-center gap-2 rounded-lg px-2.5 py-2 text-sm transition-colors md:gap-3 md:px-3 ${
                active ? "bg-slate-800 text-white" : "hover:bg-slate-800/60 hover:text-white"
              }`}
            >
              <Icon size={17} />
              <span className="md:flex-1">{label}</span>
              {href === "/approvals" && pending > 0 && (
                <span className="rounded-full bg-amber-400 px-2 py-0.5 text-xs font-semibold text-slate-900">{pending}</span>
              )}
            </Link>
          );
        })}
      </nav>

      <div className="mt-auto hidden border-t border-slate-800 px-5 py-4 text-xs md:block">
        {offline ? (
          <p className="flex items-center gap-2 text-red-300">
            <span className="h-2 w-2 rounded-full bg-red-400" /> API offline
          </p>
        ) : status ? (
          <dl className="space-y-1.5 text-slate-400">
            <div className="flex items-center gap-2">
              <span className={`h-2 w-2 rounded-full ${status.agent_ready ? "bg-emerald-400" : "bg-amber-400"}`} />
              <span className="text-slate-300">{status.agent_ready ? "Agent ready" : "Agent needs an LLM key"}</span>
            </div>
            <div className="flex items-center gap-2">
              <Database size={12} /> <span>{status.backend}</span>
            </div>
            <div className="truncate" title={status.llm_model}>
              Model: <span className="text-slate-300">{status.llm_model}</span>
            </div>
            <div>
              Data as of <span className="text-slate-300">{status.as_of}</span>
            </div>
            {status.demo && (
              <div className="mt-3 rounded-md bg-slate-800 px-2.5 py-2 leading-relaxed text-slate-400">
                <span className="font-medium text-slate-200">Public demo.</span> Synthetic data; approvals reset when
                the app restarts. {status.demo.questions_per_hour} questions per hour,{" "}
                {status.demo.questions_left_today} left today.
              </div>
            )}
          </dl>
        ) : (
          <p className="text-slate-500">Connecting…</p>
        )}
      </div>
    </aside>
  );
}
