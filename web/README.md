# Supply Chain Copilot: dashboard

Next.js 16 (App Router, React 19, TypeScript, Tailwind CSS 4) front end for the copilot API.

```powershell
npm install
npm run dev
```

Needs the API running (`copilot serve` from the project root) on http://127.0.0.1:8000.
Set `NEXT_PUBLIC_API_URL` to point somewhere else.

- `app/page.tsx`: overview dashboard (KPIs, charts, needs-attention list, supplier scorecard)
- `app/copilot/page.tsx`: streaming chat with live tool-call trace
- `app/approvals/page.tsx`: human approval of purchase-order proposals
- `lib/api.ts`: typed API client and SSE stream parser
