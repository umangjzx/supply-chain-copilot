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
    <aside className="sticky top-0 flex h-screen w-60 shrink-0 flex-col bg-slate-900 text-slate-300">
      <div className="flex items-center gap-2.5 px-5 py-5">
        <div className="grid h-8 w-8 place-items-center rounded-lg bg-indigo-500 text-white">
          <Package size={18} />
        </div>
        <div>
          <p className="text-sm font-semibold text-white">Supply Chain</p>
          <p className="text-xs text-slate-400">Copilot</p>
        </div>
      </div>

      <nav className="mt-2 flex flex-col gap-1 px-3">
        {NAV.map(({ href, label, icon: Icon }) => {
          const active = href === "/" ? pathname === "/" : pathname.startsWith(href);
          return (
            <Link
              key={href}
              href={href}
              className={`flex items-center gap-3 rounded-lg px-3 py-2 text-sm transition-colors ${
                active ? "bg-slate-800 text-white" : "hover:bg-slate-800/60 hover:text-white"
              }`}
            >
              <Icon size={17} />
              <span className="flex-1">{label}</span>
              {href === "/approvals" && pending > 0 && (
                <span className="rounded-full bg-amber-400 px-2 py-0.5 text-xs font-semibold text-slate-900">{pending}</span>
              )}
            </Link>
          );
        })}
      </nav>

      <div className="mt-auto border-t border-slate-800 px-5 py-4 text-xs">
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
          </dl>
        ) : (
          <p className="text-slate-500">Connecting…</p>
        )}
      </div>
    </aside>
  );
}
