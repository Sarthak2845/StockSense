# StockSense demo

The [five-minute backup video](demo-backup.mp4) uses real browser captures from the native verification run. It covers owner sign-in, stock, restock, seeded conflicts, and the pending allocation recommendation.

For the full-stack run, use an isolated, freshly seeded Compose stack with the assistant profile, configured credentials, and the [assistant evaluation fixture](../db/rag_eval.sql). See [Project Explainer](../PROJECT_IMPLEMENTATION.md#setup-and-operations). Open the dashboard and CLI side by side. On the Ask tab, enter `Why was order WEB-4521 cancelled?` and open the returned conflict source. Switch the answer language to Hindi or Marathi to verify that the evidence ID stays the same. The ten-minute Phase 6 rehearsal also requires the planned time-travel slider.

| Time | Show | Evidence |
| --- | --- | --- |
| 0:00–0:40 | Describe four channels sharing the final cake tin. Sign in and select TIN-8IN. | Current and per-channel stock in the dashboard. |
| 0:40–1:25 | Run the live gate while the dashboard is open. | A signed sale changes the product timeline. The gate prints socket and channel latency. |
| 1:25–2:20 | Put TIN-8IN at one unit using owner restock if needed, then run the single-round race gate. Open the conflicts view. | One order keeps the unit and three cancellations have explanations. |
| 2:20–3:05 | Show a recorded result from the 1,000-sale worker crash gate. | Signed requests, unique stored sales, duplicate replies, and snapshot checks match. |
| 3:05–4:30 | Open the seeded suggestion and inspect its five-day evidence. Approve it and show the allocation in the database or the stock board after restock. | The reference comparison estimates five fewer cancellations and ₹450 less lost margin. |
| 4:30–5:00 | Reconcile the stock board against the ledger and summarize the remaining scope. | SQL checks remain empty for discrepancies or negative stock. |

For a one-round race, run `python simulators/race_gate.py --rounds 1` on a seeded stack. Allow the dedicated SKU to reach zero, then run `python simulators/live_gate.py` or restock it before repeating a sale. The full live gate consumes one unit after adding one. The [report](report.md) documents which measurements were executed and which remain pending. Two complete team rehearsals are the final acceptance gate.
