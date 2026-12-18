"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { AlertTriangle, ArrowDownRight, ArrowUpRight, Boxes, ClipboardCheck, IndianRupee, PackageX, RefreshCw, Sparkles, TrendingUp } from "lucide-react";
import { formatINRShort, formatNumber, getOverview, type Overview, type Risk } from "@/lib/api";
import { Card, ErrorPanel, Kpi, RISK_STYLE, RiskBadge, Skeleton } from "@/components/ui";

const CATEGORY_COLORS = ["#6366f1", "#0ea5e9", "#10b981", "#f59e0b", "#ec4899", "#8b5cf6"];
const FILTERS: Array<"ALL" | Risk> = ["ALL", "HIGH", "MEDIUM", "OVERSTOCK"];

export default function OverviewPage() {
  const [data, setData] = useState<Overview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<"ALL" | Risk>("ALL");
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setData(await getOverview());
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    getOverview().then(setData, (e: Error) => setError(e.message));
  }, []);

  const attention = useMemo(
    () => (data?.attention ?? []).filter((i) => filter === "ALL" || i.stockout_risk === filter),
    [data, filter],
  );

  if (error && !data) return <div className="p-8"><ErrorPanel message={error} /></div>;

  const k = data?.kpis;
  const revenueDelta = k && k.revenue_prev_30d ? (k.revenue_30d / k.revenue_prev_30d - 1) * 100 : 0;

  return (
    <div className="mx-auto max-w-7xl space-y-6 p-8">
      <header className="flex items-end justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">Overview</h1>
          <p className="mt-1 text-sm text-slate-500">
            Stock-out risk, demand and supplier health across 8 stores and 40 SKUs.
          </p>
        </div>
        <div className="flex gap-2">
          <button
            onClick={load}
            className="inline-flex items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700 shadow-sm hover:bg-slate-50"
          >
            <RefreshCw size={15} className={loading ? "animate-spin" : ""} /> Refresh
          </button>
          <Link
            href="/copilot?q=Which%20items%20need%20action%20today%20and%20what%20should%20we%20order%3F"
            className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-3 py-2 text-sm font-medium text-white shadow-sm hover:bg-indigo-500"
          >
            <Sparkles size={15} /> Ask the copilot
          </Link>
        </div>
      </header>

      {!k ? (
        <div className="grid grid-cols-2 gap-4 lg:grid-cols-6">
          {Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-28" />)}
        </div>
      ) : (
        <div className="grid grid-cols-2 gap-4 lg:grid-cols-6">
          <Kpi label="High risk" value={k.high} tone="danger" icon={<AlertTriangle size={15} />} hint="will stock out before a reorder lands" />
          <Kpi label="Medium risk" value={k.medium} tone="warning" icon={<TrendingUp size={15} />} hint="inside lead time + 1 week" />
          <Kpi label="Overstocked" value={k.overstock} tone="info" icon={<PackageX size={15} />} hint="over 60 days of cover" />
          <Kpi label="Inventory value" value={formatINRShort(k.inventory_value)} icon={<Boxes size={15} />} hint={`${formatNumber(k.items)} store × SKU positions`} />
          <Kpi
            label="Revenue, last 30 days"
            value={formatINRShort(k.revenue_30d)}
            icon={<IndianRupee size={15} />}
            hint={
              <span className={`inline-flex items-center gap-0.5 ${revenueDelta >= 0 ? "text-emerald-600" : "text-red-600"}`}>
                {revenueDelta >= 0 ? <ArrowUpRight size={13} /> : <ArrowDownRight size={13} />}
                {Math.abs(revenueDelta).toFixed(1)}% vs prior 30 days
              </span>
            }
          />
          <Link href="/approvals" className="block">
            <Kpi label="Awaiting approval" value={k.pending_proposals} icon={<ClipboardCheck size={15} />} hint="purchase-order proposals →" />
          </Link>
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-3">
        <Card title="Revenue by category" subtitle="Daily, last 90 days" className="lg:col-span-2">
          {!data ? <Skeleton className="h-72" /> : (
            <ResponsiveContainer width="100%" height={288}>
              <AreaChart data={data.revenue_trend} margin={{ left: 8, right: 8 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#eef2f7" vertical={false} />
                <XAxis dataKey="sale_date" tickFormatter={(d: string) => d.slice(5)} tick={{ fontSize: 11, fill: "#64748b" }} minTickGap={28} />
                <YAxis tickFormatter={(v: number) => `₹${(v / 1e5).toFixed(1)}L`} tick={{ fontSize: 11, fill: "#64748b" }} width={56} />
                <Tooltip formatter={(v) => formatINRShort(Number(v))} labelStyle={{ fontWeight: 600 }} />
                <Legend iconType="circle" wrapperStyle={{ fontSize: 12 }} />
                {data.categories.map((c, i) => (
                  <Area key={c} type="monotone" dataKey={c} stackId="1" stroke={CATEGORY_COLORS[i]} fill={CATEGORY_COLORS[i]} fillOpacity={0.25} strokeWidth={1.5} />
                ))}
              </AreaChart>
            </ResponsiveContainer>
          )}
        </Card>

        <Card title="Risk by store" subtitle="Store × SKU positions">
          {!data ? <Skeleton className="h-72" /> : (
            <ResponsiveContainer width="100%" height={288}>
              <BarChart data={data.risk_by_store} layout="vertical" margin={{ left: 0, right: 8 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#eef2f7" horizontal={false} />
                <XAxis type="number" tick={{ fontSize: 11, fill: "#64748b" }} />
                <YAxis type="category" dataKey="store_id" tick={{ fontSize: 11, fill: "#64748b" }} width={40} />
                <Tooltip labelFormatter={(id) => data.risk_by_store.find((s) => s.store_id === id)?.store_name ?? String(id)} />
                {(["HIGH", "MEDIUM", "OVERSTOCK", "LOW"] as Risk[]).map((r) => (
                  <Bar key={r} dataKey={r} name={RISK_STYLE[r].label} stackId="r" fill={RISK_STYLE[r].color} />
                ))}
              </BarChart>
            </ResponsiveContainer>
          )}
        </Card>
      </div>

      <Card
        title="Needs attention"
        subtitle="Sorted by urgency. Days of cover uses the higher of 7- and 28-day demand."
        action={
          <div className="flex gap-1 rounded-lg bg-slate-100 p-1">
            {FILTERS.map((f) => (
              <button
                key={f}
                onClick={() => setFilter(f)}
                className={`rounded-md px-2.5 py-1 text-xs font-medium ${filter === f ? "bg-white text-slate-900 shadow-sm" : "text-slate-500 hover:text-slate-700"}`}
              >
                {f === "ALL" ? "All" : RISK_STYLE[f].label}
              </button>
            ))}
          </div>
        }
      >
        <div className="-mx-5 -my-5 overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-left text-xs text-slate-500">
              <tr>
                {["Risk", "Store", "Product", "On hand", "On order", "Demand / day (7d)", "Trend", "Days of cover", "Lead time", "Supplier", ""].map((h) => (
                  <th key={h} className="whitespace-nowrap px-4 py-2.5 font-medium">{h}</th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {!data && <tr><td colSpan={11} className="p-4"><Skeleton className="h-40" /></td></tr>}
              {attention.map((i) => {
                const trend = i.demand_trend_ratio ?? 1;
                const question = i.stockout_risk === "OVERSTOCK"
                  ? `${i.product_name} (${i.sku}) at ${i.store_id} is overstocked. What should we do?`
                  : `Replenish ${i.product_name} (${i.sku}) at ${i.store_id} following our policy.`;
                return (
                  <tr key={`${i.store_id}-${i.sku}`} className="hover:bg-slate-50/70">
                    <td className="px-4 py-2.5"><RiskBadge risk={i.stockout_risk} /></td>
                    <td className="whitespace-nowrap px-4 py-2.5">
                      <span className="font-medium text-slate-900">{i.store_id}</span>
                      <span className="ml-1.5 text-slate-500">{i.store_name}</span>
                    </td>
                    <td className="whitespace-nowrap px-4 py-2.5">
                      {i.product_name} <span className="text-xs text-slate-400">{i.sku}</span>
                    </td>
                    <td className="px-4 py-2.5 tabular-nums">{formatNumber(i.on_hand_units)}</td>
                    <td className="px-4 py-2.5 tabular-nums text-slate-500">{formatNumber(i.on_order_units)}</td>
                    <td className="px-4 py-2.5 tabular-nums">{i.avg_daily_demand_7d.toFixed(1)}</td>
                    <td className={`whitespace-nowrap px-4 py-2.5 tabular-nums ${trend >= 1.3 ? "font-medium text-red-600" : trend <= 0.8 ? "text-sky-600" : "text-slate-500"}`}>
                      {trend >= 1 ? "↑" : "↓"} {trend.toFixed(2)}×
                    </td>
                    <td className="px-4 py-2.5 tabular-nums font-medium">{i.days_of_cover ?? "—"}</td>
                    <td className="px-4 py-2.5 tabular-nums text-slate-500">{i.lead_time_days}d</td>
                    <td className="whitespace-nowrap px-4 py-2.5 text-slate-600">{i.supplier_name}</td>
                    <td className="px-4 py-2.5 text-right">
                      <Link href={`/copilot?q=${encodeURIComponent(question)}`} className="inline-flex items-center gap-1 text-xs font-medium text-indigo-600 hover:text-indigo-500">
                        <Sparkles size={13} /> Ask
                      </Link>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Card>

      <Card title="Supplier scorecard" subtitle="On-time delivery measured on received purchase orders">
        <div className="-mx-5 -my-5 overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-left text-xs text-slate-500">
              <tr>
                {["Supplier", "On-time rate", "Avg delay", "Lead time", "MOQ", "Payment", "POs", "Spend"].map((h) => (
                  <th key={h} className="whitespace-nowrap px-4 py-2.5 font-medium">{h}</th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data?.suppliers.map((s) => {
                const pct = s.on_time_rate * 100;
                const color = pct < 80 ? "bg-red-500" : pct < 90 ? "bg-amber-500" : "bg-emerald-500";
                return (
                  <tr key={s.supplier_id}>
                    <td className="whitespace-nowrap px-4 py-2.5 font-medium text-slate-900">
                      {s.supplier_name}
                      {pct < 80 && <span className="ml-2 rounded bg-red-50 px-1.5 py-0.5 text-xs font-medium text-red-700">High risk</span>}
                    </td>
                    <td className="px-4 py-2.5">
                      <div className="flex items-center gap-2">
                        <div className="h-1.5 w-28 rounded-full bg-slate-100">
                          <div className={`h-1.5 rounded-full ${color}`} style={{ width: `${pct}%` }} />
                        </div>
                        <span className="tabular-nums">{pct.toFixed(1)}%</span>
                      </div>
                    </td>
                    <td className="px-4 py-2.5 tabular-nums">{s.avg_delay_days.toFixed(2)}d</td>
                    <td className="px-4 py-2.5 tabular-nums">{s.lead_time_days}d</td>
                    <td className="px-4 py-2.5 tabular-nums">{formatNumber(s.min_order_qty)}</td>
                    <td className="px-4 py-2.5 text-slate-600">{s.payment_terms}</td>
                    <td className="px-4 py-2.5 tabular-nums">{formatNumber(s.total_pos)}</td>
                    <td className="px-4 py-2.5 tabular-nums">{formatINRShort(s.total_spend)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}
