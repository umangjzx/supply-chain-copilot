"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  Bot, ChevronRight, ClipboardCheck, Database, FileSearch, LineChart, Loader2, Send, Square, Table2, Trash2, User, Wrench,
} from "lucide-react";
import { streamChat, type ChatMessage, type FinalAnswer, type ToolStep } from "@/lib/api";

interface Turn {
  role: "user" | "assistant";
  content: string;
  steps?: ToolStep[];
  meta?: Omit<FinalAnswer, "answer">;
  error?: string;
}

const TOOLS: Record<string, { label: string; icon: typeof Database }> = {
  run_sql: { label: "Queried the lakehouse", icon: Database },
  describe_table: { label: "Read a table schema", icon: Table2 },
  list_tables: { label: "Listed tables", icon: Table2 },
  forecast_demand: { label: "Forecast demand and replenishment", icon: LineChart },
  search_documents: { label: "Searched contracts and policy", icon: FileSearch },
  draft_purchase_order: { label: "Drafted a purchase order", icon: ClipboardCheck },
};

const EXAMPLES = [
  "Which store-SKU combinations are at HIGH stockout risk right now?",
  "Which supplier is least reliable, and what does their contract say about late deliveries?",
  "Forecast Chocolate Bar (SKU-028) at ST01 for 14 days. When do we run out?",
  "Replenish Coconut Water (SKU-014) at ST02 following our policy.",
  "Which items are overstocked and what does our policy say to do?",
  "Who has to approve a purchase order worth ₹2,50,000?",
];

const STORAGE_KEY = "copilot-chat";
// Module-level so a ?q= question runs once even when React mounts the page twice (dev Strict Mode).
let lastAutoQuestion: { q: string; at: number } | null = null;

function StepCard({ step }: { step: ToolStep }) {
  const [open, setOpen] = useState(false);
  const meta = TOOLS[step.tool] ?? { label: step.tool, icon: Wrench };
  const Icon = meta.icon;
  let args: Record<string, unknown> = {};
  try {
    args = JSON.parse(step.arguments || "{}");
  } catch {}
  const summary = step.tool === "run_sql" ? null
    : Object.entries(args).map(([k, v]) => `${k}: ${String(v)}`).join(" · ");
  const resultText = JSON.stringify(step.result, null, 2);

  return (
    <div className={`rounded-lg border text-xs ${step.ok ? "border-slate-200 bg-slate-50/60" : "border-amber-200 bg-amber-50"}`}>
      <button onClick={() => setOpen(!open)} className="flex w-full items-center gap-2 px-3 py-2 text-left">
        <ChevronRight size={14} className={`shrink-0 text-slate-400 transition-transform ${open ? "rotate-90" : ""}`} />
        <Icon size={14} className={`shrink-0 ${step.ok ? "text-indigo-500" : "text-amber-600"}`} />
        <span className="shrink-0 whitespace-nowrap font-medium text-slate-700">{meta.label}</span>
        <span className="min-w-0 flex-1 truncate text-slate-500">{summary}</span>
        {!step.ok && <span className="shrink-0 font-medium text-amber-700">error, retried</span>}
        <span className="ml-auto shrink-0 tabular-nums text-slate-400">{step.seconds.toFixed(2)}s</span>
      </button>
      {step.tool === "run_sql" && typeof args.query === "string" && (
        <pre className="mx-3 mb-2 overflow-x-auto rounded-md bg-slate-900 p-2.5 font-mono text-[11px] leading-relaxed text-slate-100">{args.query}</pre>
      )}
      {open && (
        <pre className="mx-3 mb-3 max-h-72 overflow-auto rounded-md border border-slate-200 bg-white p-2.5 font-mono text-[11px] text-slate-700">
          {resultText.length > 6000 ? resultText.slice(0, 6000) + "\n…" : resultText}
        </pre>
      )}
    </div>
  );
}

export default function CopilotPage() {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [liveSteps, setLiveSteps] = useState<ToolStep[]>([]);
  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const startedRef = useRef(false);

  // Restore the conversation, then run a question passed as ?q= from the dashboard.
  useEffect(() => {
    if (startedRef.current) return;
    startedRef.current = true;
    let restored: Turn[] = [];
    try {
      restored = JSON.parse(sessionStorage.getItem(STORAGE_KEY) ?? "[]");
    } catch {}
    setTurns(restored);
    const q = new URLSearchParams(window.location.search).get("q");
    if (q) {
      window.history.replaceState(null, "", "/copilot");
      const duplicate = lastAutoQuestion?.q === q && Date.now() - lastAutoQuestion.at < 5000;
      lastAutoQuestion = { q, at: Date.now() };
      if (!duplicate) void send(q, restored);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(turns));
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [turns, liveSteps]);

  async function send(text: string, base: Turn[] = turns) {
    const question = text.trim();
    if (!question || busy) return;
    const history: Turn[] = [...base, { role: "user", content: question }];
    setTurns(history);
    setInput("");
    setBusy(true);
    setLiveSteps([]);
    const controller = new AbortController();
    abortRef.current = controller;
    const collected: ToolStep[] = [];
    try {
      const messages: ChatMessage[] = history
        .filter((t) => !t.error)
        .map((t) => ({ role: t.role, content: t.content }));
      const final = await streamChat(messages, (step) => {
        collected.push(step);
        setLiveSteps([...collected]);
      }, controller.signal);
      const { answer, ...meta } = final;
      setTurns([...history, { role: "assistant", content: answer, steps: collected, meta }]);
      if (final.tools_used.includes("draft_purchase_order")) window.dispatchEvent(new Event("proposals-changed"));
    } catch (e) {
      const aborted = (e as Error).name === "AbortError";
      setTurns([...history, { role: "assistant", content: "", steps: collected, error: aborted ? "Stopped." : (e as Error).message }]);
    } finally {
      setBusy(false);
      setLiveSteps([]);
      abortRef.current = null;
    }
  }

  return (
    <div className="flex h-[calc(100dvh-3.5rem)] flex-col md:h-dvh">
      <header className="flex items-center justify-between border-b border-slate-200 bg-white px-8 py-4">
        <div>
          <h1 className="text-lg font-semibold text-slate-900">Copilot</h1>
          <p className="text-xs text-slate-500">
            Plans, queries the lakehouse, forecasts, reads contracts and drafts orders. Every number comes from a tool call.
          </p>
        </div>
        {turns.length > 0 && !busy && (
          <button onClick={() => setTurns([])} className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm text-slate-500 hover:bg-slate-100">
            <Trash2 size={14} /> New chat
          </button>
        )}
      </header>

      <div className="flex-1 overflow-y-auto">
        <div className="mx-auto max-w-4xl space-y-6 px-8 py-8">
          {turns.length === 0 && !busy && (
            <div className="py-10 text-center">
              <div className="mx-auto grid h-12 w-12 place-items-center rounded-xl bg-indigo-50 text-indigo-600">
                <Bot size={24} />
              </div>
              <h2 className="mt-4 text-lg font-semibold text-slate-900">What should we look at?</h2>
              <p className="mt-1 text-sm text-slate-500">Try one of these, or ask your own question.</p>
              <div className="mt-6 grid gap-3 text-left sm:grid-cols-2">
                {EXAMPLES.map((q) => (
                  <button key={q} onClick={() => send(q)} className="rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-700 shadow-sm transition hover:border-indigo-300 hover:shadow">
                    {q}
                  </button>
                ))}
              </div>
            </div>
          )}

          {turns.map((t, i) =>
            t.role === "user" ? (
              <div key={i} className="flex justify-end gap-3">
                <div className="max-w-[80%] rounded-2xl rounded-tr-sm bg-indigo-600 px-4 py-2.5 text-sm text-white">{t.content}</div>
                <div className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-slate-200 text-slate-600"><User size={16} /></div>
              </div>
            ) : (
              <div key={i} className="flex gap-3">
                <div className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-indigo-100 text-indigo-600"><Bot size={16} /></div>
                <div className="min-w-0 flex-1 space-y-3">
                  {t.steps && t.steps.length > 0 && (
                    <div className="space-y-1.5">{t.steps.map((s, j) => <StepCard key={j} step={s} />)}</div>
                  )}
                  {t.error ? (
                    <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{t.error}</div>
                  ) : (
                    <div className="rounded-2xl rounded-tl-sm border border-slate-200 bg-white px-5 py-4 shadow-sm">
                      <div className="markdown text-slate-800">
                        <ReactMarkdown remarkPlugins={[remarkGfm]}>{t.content}</ReactMarkdown>
                      </div>
                      {t.meta && (
                        <p className="mt-3 border-t border-slate-100 pt-2 text-xs text-slate-400">
                          {t.meta.tools_used.length} tool call{t.meta.tools_used.length === 1 ? "" : "s"} · {t.meta.seconds}s ·{" "}
                          {(t.meta.usage.prompt_tokens + t.meta.usage.completion_tokens).toLocaleString()} tokens
                        </p>
                      )}
                    </div>
                  )}
                  {t.meta?.tools_used.includes("draft_purchase_order") && (
                    <Link href="/approvals" className="inline-flex items-center gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800 hover:bg-amber-100">
                      <ClipboardCheck size={15} /> A purchase-order proposal is waiting for approval →
                    </Link>
                  )}
                </div>
              </div>
            ),
          )}

          {busy && (
            <div className="flex gap-3">
              <div className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-indigo-100 text-indigo-600"><Bot size={16} /></div>
              <div className="min-w-0 flex-1 space-y-1.5">
                {liveSteps.map((s, j) => <StepCard key={j} step={s} />)}
                <div className="flex items-center gap-2 px-1 py-1.5 text-sm text-slate-500">
                  <Loader2 size={15} className="animate-spin" />
                  {liveSteps.length === 0 ? "Planning…" : "Working…"}
                </div>
              </div>
            </div>
          )}
          <div ref={bottomRef} />
        </div>
      </div>

      <div className="border-t border-slate-200 bg-white px-8 py-4">
        <form
          className="mx-auto flex max-w-4xl items-end gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            void send(input);
          }}
        >
          <textarea
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                void send(input);
              }
            }}
            rows={1}
            placeholder="Ask about stock, demand, suppliers, contracts, or ask it to replenish…"
            className="max-h-40 min-h-[44px] flex-1 resize-none rounded-xl border border-slate-300 px-4 py-2.5 text-sm shadow-sm outline-none focus:border-indigo-400 focus:ring-2 focus:ring-indigo-100"
          />
          {busy ? (
            <button type="button" onClick={() => abortRef.current?.abort()} className="grid h-11 w-11 place-items-center rounded-xl bg-slate-200 text-slate-700 hover:bg-slate-300" title="Stop">
              <Square size={16} />
            </button>
          ) : (
            <button type="submit" disabled={!input.trim()} className="grid h-11 w-11 place-items-center rounded-xl bg-indigo-600 text-white hover:bg-indigo-500 disabled:opacity-40" title="Send">
              <Send size={16} />
            </button>
          )}
        </form>
      </div>
    </div>
  );
}
