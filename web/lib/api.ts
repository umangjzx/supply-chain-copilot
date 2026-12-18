// Typed client for the FastAPI backend (`copilot serve`).

// Empty string = same origin (the demo container serves the dashboard and the API together).
const configured = process.env.NEXT_PUBLIC_API_URL;
export const API_URL = configured === undefined ? "http://127.0.0.1:8000" : configured.replace(/\/$/, "");

export type Risk = "HIGH" | "MEDIUM" | "LOW" | "OVERSTOCK";

export interface Status {
  backend: string;
  as_of: string;
  currency: string;
  llm_provider: string;
  llm_model: string;
  agent_ready: boolean;
  agent_error: string | null;
  retriever: string | null;
  demo: { questions_per_hour: number; questions_left_today: number; max_question_chars: number } | null;
}

export interface InventoryItem {
  store_id: string;
  store_name: string;
  region: string;
  sku: string;
  product_name: string;
  category: string;
  supplier_name: string;
  lead_time_days: number;
  on_hand_units: number;
  on_order_units: number;
  avg_daily_demand_7d: number;
  avg_daily_demand_28d: number;
  demand_trend_ratio: number | null;
  days_of_cover: number | null;
  days_of_cover_incl_on_order: number | null;
  inventory_value: number;
  stockout_risk: Risk;
}

export interface Supplier {
  supplier_id: string;
  supplier_name: string;
  lead_time_days: number;
  min_order_qty: number;
  payment_terms: string;
  total_pos: number;
  on_time_rate: number;
  avg_delay_days: number;
  max_delay_days: number;
  total_spend: number;
}

export interface Overview {
  kpis: {
    high: number;
    medium: number;
    overstock: number;
    items: number;
    inventory_value: number;
    revenue_30d: number;
    revenue_prev_30d: number;
    margin_30d: number;
    pending_proposals: number;
  };
  risk_by_store: Array<{ store_id: string; store_name: string } & Record<Risk, number>>;
  attention: InventoryItem[];
  suppliers: Supplier[];
  categories: string[];
  revenue_trend: Array<{ sale_date: string } & Record<string, number | string>>;
}

export interface Proposal {
  proposal_id: string;
  created_at: string;
  store_id: string;
  sku: string;
  supplier_id: string;
  quantity: number;
  unit_cost: number;
  total_cost: number;
  reason: string;
  approval_level: string;
  status: "PENDING_APPROVAL" | "APPROVED" | "REJECTED";
  decided_by: string | null;
  decided_at: string | null;
  decision_note: string | null;
}

export interface ToolStep {
  tool: string;
  arguments: string;
  result: unknown;
  ok: boolean;
  seconds: number;
}

export interface FinalAnswer {
  answer: string;
  seconds: number;
  usage: { prompt_tokens: number; completion_tokens: number };
  tools_used: string[];
}

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, { cache: "no-store", ...init });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {}
    throw new Error(`${res.status}: ${detail}`);
  }
  return res.json() as Promise<T>;
}

export const getStatus = () => request<Status>("/api/status");
export const getOverview = () => request<Overview>("/api/overview");
export const getProposals = () => request<{ proposals: Proposal[] }>("/api/proposals").then((r) => r.proposals);

export const decideProposal = (id: string, approve: boolean, reviewer: string, note: string) =>
  request<{ proposals: Proposal[] }>(`/api/proposals/${encodeURIComponent(id)}/decision`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ approve, reviewer, note }),
  }).then((r) => r.proposals);

/** Stream an agent turn: calls onStep for each tool call, resolves with the final answer. */
export async function streamChat(
  messages: ChatMessage[],
  onStep: (step: ToolStep) => void,
  signal?: AbortSignal,
): Promise<FinalAnswer> {
  const res = await fetch(`${API_URL}/api/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ messages }),
    signal,
  });
  if (!res.ok || !res.body) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {}
    throw new Error(detail);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let boundary: number;
    while ((boundary = buffer.indexOf("\n\n")) !== -1) {
      const block = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      const event = /^event: (.+)$/m.exec(block)?.[1];
      const data = /^data: (.+)$/m.exec(block)?.[1];
      if (!event || !data) continue;
      const payload = JSON.parse(data);
      if (event === "step") onStep(payload as ToolStep);
      else if (event === "final") return payload as FinalAnswer;
      else if (event === "error") throw new Error(payload.message);
    }
  }
  throw new Error("The stream ended without an answer.");
}

// ---------------------------------------------------------------- formatting
const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 });
export const formatINR = (n: number) => inr.format(n);

/** ₹42.7 L / ₹1.2 Cr style, as Indian finance teams read it. */
export function formatINRShort(n: number): string {
  if (Math.abs(n) >= 1e7) return `₹${(n / 1e7).toFixed(2)} Cr`;
  if (Math.abs(n) >= 1e5) return `₹${(n / 1e5).toFixed(1)} L`;
  return inr.format(n);
}

export const formatNumber = (n: number) => new Intl.NumberFormat("en-IN").format(n);
