# Inventory Replenishment Policy (Internal SOP-INV-004)

Owner: Supply Chain Planning. Applies to all stores of Copilot Retail Pvt Ltd (fictional). Version 3.1, effective 1 October 2026.

## 1. Purpose
Keep products on shelf at the target service level while limiting excess stock, waste of perishables and
working capital. This policy governs how replenishment orders are calculated, proposed and approved.

## 2. Service level and safety stock
The target in-stock service level is 95% for all SKUs (z = 1.65) and 98% for the top 10 SKUs by revenue in each store.
Safety stock = z x standard deviation of daily demand (last 28 days) x square root of lead time in days.
When recent 7-day demand is more than 30% above the 28-day average, planners must use the 7-day average as the planning demand.

## 3. Reorder rule
Stores are reviewed every 7 days (review period). Order quantity = forecast demand over (lead time + review period)
+ safety stock - on-hand units - units already on order. Quantities are rounded up to the nearest 10 units and must
meet the supplier's minimum order quantity (MOQ) from the supply agreement.
An order must be raised immediately, outside the weekly review, when the projected stockout date falls within the supplier lead time.

## 4. Perishables
For Fresh Produce and Dairy, never order more than can be sold within the product's shelf life.
If the MOQ is larger than what can be sold before expiry, split the order across stores in the same region or escalate to the category manager.

## 5. Unreliable suppliers
A supplier whose measured on-time delivery rate is below 80% is flagged as high risk.
For high-risk suppliers add a 20% buffer to the lead time when calculating order quantities, and consider expedited delivery
when a stockout is projected within the lead time. Persistent failures must be reported to Procurement for alternate sourcing.

## 6. Approval matrix
All purchase orders proposed by planners or by the AI copilot are created with status PENDING_APPROVAL; nothing is sent to a supplier without human approval.
- Total value up to INR 1,00,000: Store Manager approval.
- Above INR 1,00,000 and up to INR 5,00,000: Regional Manager approval.
- Above INR 5,00,000: Regional Manager and Head of Finance approval.
Expedite surcharges always require Regional Manager approval regardless of order value.

## 7. Overstock
Stock with more than 60 days of cover is classed as overstock. Do not reorder overstocked SKUs; propose an inter-store
transfer to stores in the same region with HIGH stockout risk for that SKU, or a markdown for slow movers.

## 8. Audit
Every proposal must record the reason, the data used (forecast, on-hand, lead time) and the approver. The AI copilot
must not approve its own proposals and must state assumptions clearly.
