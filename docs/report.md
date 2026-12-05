# StockSense project report

## 1. Introduction

A seller can have one cake tin in the warehouse while four storefronts show it as available. Each channel can accept the same final unit before seeing a stock update. StockSense brings those attempts into a shared event ledger and assigns scarce inventory with a recorded reason. The current implementation targets a local, single-seller environment with simulated Amazon, Flipkart, website, and POS channels.

The [presentation slides](slides.html) open directly in a browser. The [five-minute backup](demo-backup.mp4) narrates browser captures from the local verification. The [demo script](demo-script.md) covers the full-stack rehearsal.

## 2. Literature survey

**Event sourcing.** A history of immutable events lets a system reconstruct state at a past time and maintain a faster read projection. StockSense stores signed changes in the event ledger and updates the product's snapshot in the same transaction. It also enforces append-only access at the table level. A Kafka Streams benchmark compares an event-sourced financial system with a CRUD implementation. Its workloads differ from the inventory workload here. [Azure Architecture Center, Event Sourcing](https://learn.microsoft.com/en-us/azure/architecture/patterns/event-sourcing) · [IEEE Xplore, Event Sourcing with Kafka Streams](https://ieeexplore.ieee.org/abstract/document/11418216)

**Idempotency and delivery.** AWS describes using a caller-supplied request identifier to make retries reproducible and rejecting an identifier reused with a changed payload. StockSense accepts a key for restocks and uses a channel plus external event ID for incoming events. RabbitMQ publisher confirms and consumer acknowledgements cover opposite ends of broker delivery. The processor commits before acknowledging, so the database can discard a redelivery as a duplicate. [AWS Builders' Library, Making retries safe](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/) · [RabbitMQ, Acknowledgements and confirms](https://www.rabbitmq.com/docs/confirms)

**Inventory allocation.** Deshpande, Cohen and Donohue model threshold rationing when demand classes face different shortage costs. StockSense evaluates a simpler fixed reservation using observed order attempts, channel information, and margins. The historical replay is a deterministic comparison for the same inputs. [Deshpande et al., Management Science, 2003](https://pubsonline.informs.org/doi/10.1287/mnsc.49.6.683.16022)

**Retrieval-augmented generation.** Lewis et al. combine a parametric generator with a retrievable document index. StockSense indexes events, conflicts, stock discrepancies, and marketplace notes. The optional generator sees the retrieved context, and inventory totals come from fixed SQL. [Lewis et al., NeurIPS, 2020](https://papers.neurips.cc/paper_files/paper/2020/hash/6b493230205f780e1bc26945df7481e5-Abstract.html)

## 3. Gap analysis

| Reference | Documented capability | StockSense project focus |
| --- | --- | --- |
| Shopify | Tracks on-hand, available, committed, and reserved inventory by location. [Shopify developer docs](https://shopify.dev/docs/apps/build/inventory-management-apps/manage-quantities-states) | Records competing attempts from four simulated sales channels in one ledger and scores the conflict. |
| Amazon Seller Central | Provides listing inventory snapshots and tools for reconciling with the seller's records. [Amazon inventory reports](https://sellercentral.amazon.com/help/hub/reference/external/G561?locale=en-US) | Provides one event history and explains each losing order with its competing event and score. |
| Inventory rationing research | Studies thresholds for demand classes with different costs. [Deshpande et al.](https://pubsonline.informs.org/doi/10.1287/mnsc.49.6.683.16022) | Gives the seller an approval decision tied to a SKU, conflict IDs, and estimated loss under two policies. |

The comparison describes the cited inventory workflows. It makes no claim about every feature or third-party integration available in those ecosystems.

## 4. Requirements

The core requirements are one auditable stock balance, no negative committed inventory, duplicate-safe processing, recoverable channel delivery, and explanatory conflict records. Staff can view inventory and sell at POS. Owners can restock and approve or reject suggestions. Target acceptance gates specify 1,000 signed sales with 20% resends and a processor interruption, 200 last-unit races across two workers, and a signed sale visible in the dashboard and channels within two seconds. See the [PRD](<../StockSense — PRD & Implementation Plan.md>).

## 5. Design

The [Project Explainer](../PROJECT_IMPLEMENTATION.md) contains the architecture, sequence diagram, data model, interface map, configuration, and operations. Intake verifies and normalizes requests. The broker delivers to competing processors. PostgreSQL serializes writes for a product, then makes a stock revision and WebSocket notice visible. A notifier independently retries the channel updates.

## 6. Algorithms

- **Duplicate handling.** Redis cuts repeated queue work. The permanent database key prevents repeated changes after redelivery.
- **Conflict resolution.** A product row lock serializes stock decisions. The processor scores recent eligible orders by margin, customer value, cancellation penalty, and lateness. A replacement can reclaim units only after covering other channels' reservations.
- **Projection.** Positive and negative event quantities sum to the snapshot. The stock check and append-only triggers enforce the ledger invariants.
- **What-if replay.** The replay recovers opening inventory and historical demand and tests each candidate under the same events. It estimates margin and order-level cancellations with chronological first-fit. The owner reviews a candidate supported by at least five conflicts before it changes live behavior.

## 7. Implementation

The stack combines Node.js, FastAPI, a Python processor and replay job, PostgreSQL, RabbitMQ, Redis, and a static dashboard. The APIs retain event history and historical stock queries. New channel state persists separately in SQLite, and its versioned updates prevent older stock from overwriting newer stock. The optional [demo seed](../db/demo_suggestions.sql) creates a dedicated SKU and five historical days of demand without changing any existing product.

## 8. Evaluation

| Check | Evidence |
| --- | --- |
| Intake tests | 41 passing tests across HMAC, normalization, and intake behavior. |
| API and worker suites | 18 API tests and 31 worker tests passed against disposable PostgreSQL 18, including concurrent stock writes, idempotent restock, the read-only what-if comparison, suggestions, and reservation protection. The local inventory test fixture substituted an array for the unused vector field. |
| Browser and channel check | Chrome verified owner login, processing a restock, inspecting conflicts, and approving the seeded recommendation. In one native run the stock board updated in 394 ms and all four simulated channels in 1,098 ms. A separate authenticated WebSocket probe received a committed restock update in 149 ms and verified that an invalid token is rejected. The channel check also confirmed stale revisions are ignored and injected drift is visible. |
| Simulator scenarios | All five HTTP chaos modes passed against a local capture receiver. The receiver checked HMAC signatures, identical resends, all four race paths, and cancel-before-sale order. |
| Worker crash during 1,000 sales and 200 resends | 1,000 unique sales accepted and stored, all 200 resends recognized, and zero snapshot mismatches or negative stock. |
| 200 races with two processor replicas | Zero oversells and 600 explained cancellations. |
| Signed sale to dashboard and four channel endpoints | 7 ms to the authenticated dashboard WebSocket and 232 ms to the four simulator stock views in the recorded CI run. |
| Repeat live demand after approval | Two cancellations before approval and one after. |
| Retrieval QA | 10 of 10 answers passed with actual MiniLM and pgvector, including text, exact evidence IDs, and source lookups. Reindexing the same data wrote zero records. [CI run](https://github.com/Sarthak2845/StockSense/actions/runs/47530993979) |
| Load and reconciliation | Pending their corresponding backlog implementations. |

The [inventory CI logs](https://github.com/Sarthak2845/StockSense/actions/runs/47530993979/job/145707912260) contain the four Docker gate results. The crash test stopped the workers while RabbitMQ was still accepting orders.

The synthetic replay case is designed around two units per day for five days. The same daily demand contains one two-unit counter order worth ₹10 in margin and two one-unit Amazon orders worth ₹50 each. The baseline consumes stock on the first order. Reserving two units for Amazon shifts which orders can be filled.

| Five-day replay | Modelled cancellations | Modelled lost margin |
| --- | ---: | ---: |
| Baseline | 10 | ₹500 |
| Reserve two for Amazon | 5 | ₹50 |
| Estimated difference | 5 fewer | ₹450 less |

```mermaid
xychart-beta
  title "Cancellations in the five-day replay"
  x-axis ["Baseline", "Amazon reservation"]
  y-axis "Cancelled orders" 0 --> 10
  bar [10, 5]
```

## 9. Limitations

The platform simulates marketplace APIs, uses a single inventory pool, and evaluates fixed historical demand. Replay differs from the live processor's score-based replacements and uses current cost data. The dashboard's live signal is transient, so it reloads from the API when it reconnects. A full production rollout would require scoped credentials, tenant isolation, marketplace reconciliation, security and load testing, and operations monitoring.

## 10. Conclusion

StockSense gives marketplace intake, inventory decisions, and owner-reviewed allocations a shared audit record. The implementation supports examining individual outcomes and comparing allocation policies against the same demand. The remaining end-to-end and rehearsal evidence is tracked in the [Project Explainer](../PROJECT_IMPLEMENTATION.md#verification-and-open-work).
