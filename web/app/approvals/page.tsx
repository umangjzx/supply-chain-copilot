"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Check, ClipboardCheck, ShieldCheck, X } from "lucide-react";
import { decideProposal, formatINR, formatNumber, getProposals, type Proposal } from "@/lib/api";
import { Card, ErrorPanel, Skeleton } from "@/components/ui";

const STATUS_STYLE: Record<Proposal["status"], string> = {
  PENDING_APPROVAL: "bg-amber-50 text-amber-800 ring-amber-600/20",
  APPROVED: "bg-emerald-50 text-emerald-700 ring-emerald-600/20",
  REJECTED: "bg-slate-100 text-slate-600 ring-slate-500/20",
};

const when = (s: string | null) => (s ? new Date(s.replace(" ", "T")).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" }) : "—");

export default function ApprovalsPage() {
  const [proposals, setProposals] = useState<Proposal[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reviewer, setReviewer] = useState(() =>
    typeof window === "undefined" ? "Store Manager" : localStorage.getItem("reviewer") ?? "Store Manager");
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [working, setWorking] = useState<string | null>(null);

  useEffect(() => {
    getProposals().then(setProposals, (e: Error) => setError(e.message));
  }, []);

  async function decide(p: Proposal, approve: boolean) {
    setWorking(p.proposal_id);
    try {
      setProposals(await decideProposal(p.proposal_id, approve, reviewer.trim() || "Reviewer", notes[p.proposal_id] ?? ""));
      window.dispatchEvent(new Event("proposals-changed"));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setWorking(null);
    }
  }

  if (error && !proposals) return <div className="p-8"><ErrorPanel message={error} /></div>;

  const pending = proposals?.filter((p) => p.status === "PENDING_APPROVAL") ?? [];
  const decided = proposals?.filter((p) => p.status !== "PENDING_APPROVAL") ?? [];

  return (
    <div className="mx-auto max-w-5xl space-y-6 p-8">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">Approvals</h1>
          <p className="mt-1 flex items-center gap-1.5 text-sm text-slate-500">
            <ShieldCheck size={15} className="text-emerald-600" />
            The copilot can only propose. Nothing reaches a supplier until a person approves it here.
          </p>
        </div>
        <label className="text-sm">
          <span className="mb-1 block text-xs font-medium text-slate-500">Approving as</span>
          <input
            suppressHydrationWarning
            value={reviewer}
            onChange={(e) => {
              setReviewer(e.target.value);
              localStorage.setItem("reviewer", e.target.value);
            }}
            className="w-56 rounded-lg border border-slate-300 bg-white px-3 py-2 shadow-sm outline-none focus:border-indigo-400 focus:ring-2 focus:ring-indigo-100"
          />
        </label>
      </header>

      {error && <p className="rounded-lg bg-red-50 px-4 py-2 text-sm text-red-700">{error}</p>}

      {!proposals ? (
        <Skeleton className="h-48" />
      ) : pending.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-300 bg-white p-10 text-center">
          <ClipboardCheck className="mx-auto text-slate-300" size={32} />
          <p className="mt-3 font-medium text-slate-700">Nothing waiting for approval</p>
          <p className="mt-1 text-sm text-slate-500">
            Ask the <Link href="/copilot" className="text-indigo-600 hover:underline">copilot</Link> to replenish an at-risk item.
          </p>
        </div>
      ) : (
        <div className="space-y-4">
          {pending.map((p) => (
            <article key={p.proposal_id} className="rounded-xl border border-slate-200 bg-white shadow-sm">
              <div className="flex flex-wrap items-start justify-between gap-4 p-5">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
                    <span className="font-mono">{p.proposal_id}</span>
                    <span>·</span>
                    <span>{when(p.created_at)}</span>
                    <span className={`rounded-md px-2 py-0.5 font-medium ring-1 ring-inset ${STATUS_STYLE[p.status]}`}>Pending</span>
                  </div>
                  <h3 className="mt-2 text-base font-semibold text-slate-900">
                    {formatNumber(p.quantity)} units of {p.sku} for store {p.store_id}
                  </h3>
                  <p className="mt-2 text-sm leading-relaxed text-slate-600">{p.reason}</p>
                </div>
                <div className="text-right">
                  <p className="text-2xl font-semibold tabular-nums text-slate-900">{formatINR(p.total_cost)}</p>
                  <p className="text-xs text-slate-500">{formatINR(p.unit_cost)} / unit · {p.supplier_id}</p>
                  <p className="mt-2 inline-block rounded-md bg-slate-100 px-2 py-1 text-xs font-medium text-slate-700">
                    Needs: {p.approval_level}
                  </p>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-3 border-t border-slate-100 bg-slate-50/60 px-5 py-3">
                <input
                  placeholder="Optional note for the record"
                  value={notes[p.proposal_id] ?? ""}
                  onChange={(e) => setNotes({ ...notes, [p.proposal_id]: e.target.value })}
                  className="min-w-0 flex-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm outline-none focus:border-indigo-400"
                />
                <button
                  disabled={working === p.proposal_id}
                  onClick={() => decide(p, false)}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                >
                  <X size={15} /> Reject
                </button>
                <button
                  disabled={working === p.proposal_id}
                  onClick={() => decide(p, true)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
                >
                  <Check size={15} /> Approve
                </button>
              </div>
            </article>
          ))}
        </div>
      )}

      {decided.length > 0 && (
        <Card title="History" subtitle="Every decision is recorded with who made it and when">
          <div className="-mx-5 -my-5 overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-slate-50 text-left text-xs text-slate-500">
                <tr>
                  {["Proposal", "Item", "Qty", "Value", "Status", "Decided by", "When", "Note"].map((h) => (
                    <th key={h} className="whitespace-nowrap px-4 py-2.5 font-medium">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {decided.map((p) => (
                  <tr key={p.proposal_id}>
                    <td className="px-4 py-2.5 font-mono text-xs">{p.proposal_id}</td>
                    <td className="whitespace-nowrap px-4 py-2.5">{p.sku} @ {p.store_id}</td>
                    <td className="px-4 py-2.5 tabular-nums">{formatNumber(p.quantity)}</td>
                    <td className="px-4 py-2.5 tabular-nums">{formatINR(p.total_cost)}</td>
                    <td className="px-4 py-2.5">
                      <span className={`rounded-md px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${STATUS_STYLE[p.status]}`}>
                        {p.status === "APPROVED" ? "Approved" : "Rejected"}
                      </span>
                    </td>
                    <td className="px-4 py-2.5">{p.decided_by}</td>
                    <td className="whitespace-nowrap px-4 py-2.5 text-slate-500">{when(p.decided_at)}</td>
                    <td className="px-4 py-2.5 text-slate-500">{p.decision_note || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </div>
  );
}
