import type { ReactNode } from "react";
import type { Risk } from "@/lib/api";

export function Card({ title, subtitle, action, children, className = "" }: {
  title?: string;
  subtitle?: string;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`rounded-xl border border-slate-200 bg-white shadow-sm ${className}`}>
      {(title || action) && (
        <header className="flex items-start justify-between gap-4 border-b border-slate-100 px-5 py-3.5">
          <div>
            {title && <h2 className="text-sm font-semibold text-slate-900">{title}</h2>}
            {subtitle && <p className="mt-0.5 text-xs text-slate-500">{subtitle}</p>}
          </div>
          {action}
        </header>
      )}
      <div className="p-5">{children}</div>
    </section>
  );
}

export const RISK_STYLE: Record<Risk, { label: string; className: string; color: string }> = {
  HIGH: { label: "High", className: "bg-red-50 text-red-700 ring-red-600/20", color: "#dc2626" },
  MEDIUM: { label: "Medium", className: "bg-amber-50 text-amber-800 ring-amber-600/20", color: "#f59e0b" },
  LOW: { label: "Low", className: "bg-emerald-50 text-emerald-700 ring-emerald-600/20", color: "#10b981" },
  OVERSTOCK: { label: "Overstock", className: "bg-indigo-50 text-indigo-700 ring-indigo-600/20", color: "#6366f1" },
};

export function RiskBadge({ risk }: { risk: Risk }) {
  const s = RISK_STYLE[risk];
  return (
    <span className={`inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${s.className}`}>
      {s.label}
    </span>
  );
}

export function Kpi({ label, value, hint, tone = "default", icon }: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  tone?: "default" | "danger" | "warning" | "info";
  icon?: ReactNode;
}) {
  const accent = {
    default: "text-slate-900",
    danger: "text-red-600",
    warning: "text-amber-600",
    info: "text-indigo-600",
  }[tone];
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="flex items-center justify-between text-xs font-medium text-slate-500">
        <span>{label}</span>
        <span className="text-slate-400">{icon}</span>
      </div>
      <div className={`mt-2 text-2xl font-semibold tabular-nums ${accent}`}>{value}</div>
      {hint && <div className="mt-1 text-xs text-slate-500">{hint}</div>}
    </div>
  );
}

export function ErrorPanel({ message }: { message: string }) {
  return (
    <div className="rounded-xl border border-red-200 bg-red-50 p-5 text-sm text-red-800">
      <p className="font-semibold">Can&apos;t reach the copilot API</p>
      <p className="mt-1">{message}</p>
      <p className="mt-3 text-red-700">
        Start it from the project folder with <code className="rounded bg-red-100 px-1">copilot serve</code>, then refresh.
      </p>
    </div>
  );
}

export function Skeleton({ className = "" }: { className?: string }) {
  return <div className={`animate-pulse rounded-xl bg-slate-200/70 ${className}`} />;
}
