BEGIN;

-- Soft cancel (FR-4.5): a draft message for each cancelled order, for the seller to
-- approve or discard. StockSense never sends it on its own.
CREATE TABLE IF NOT EXISTS offers (
  id                     BIGSERIAL PRIMARY KEY,
  conflict_id            BIGINT NOT NULL UNIQUE REFERENCES conflicts(id),
  product_id             INT NOT NULL REFERENCES products(id),
  channel                TEXT REFERENCES channels(code),
  order_id               TEXT,
  substitute_product_id  INT REFERENCES products(id),
  restock_eta            DATE,
  message                TEXT NOT NULL,
  status                 TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'approved', 'discarded')),
  decided_by             TEXT,
  decided_at             TIMESTAMPTZ,
  created_at             TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS offers_status_idx ON offers (status, id DESC);

DROP TRIGGER IF EXISTS dashboard_offer ON offers;
CREATE TRIGGER dashboard_offer AFTER INSERT OR UPDATE ON offers
FOR EACH ROW EXECUTE FUNCTION notify_dashboard_record('offer');

-- Reconciliation keeps at most one open drift per product and channel.
UPDATE drifts d SET resolved = true
WHERE NOT resolved AND EXISTS (
  SELECT 1 FROM drifts newer
  WHERE newer.product_id = d.product_id AND newer.channel = d.channel
    AND NOT newer.resolved AND newer.id > d.id
);
CREATE UNIQUE INDEX IF NOT EXISTS drifts_open_key ON drifts (product_id, channel) WHERE NOT resolved;

-- Every query here is small, but the stock board's lateral joins look expensive enough
-- to trigger JIT compilation, which cost 300-600 ms per refresh for about 1 ms of work.
DO $$
BEGIN
  EXECUTE format('ALTER DATABASE %I SET jit = off', current_database());
END;
$$;

COMMIT;
