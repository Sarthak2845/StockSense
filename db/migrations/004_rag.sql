BEGIN;
ALTER TABLE rag_docs ADD COLUMN IF NOT EXISTS metadata JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE rag_docs ADD COLUMN IF NOT EXISTS fingerprint TEXT;

-- Keep the newest copy if an early/manual index contained duplicates.
DELETE FROM rag_docs older USING rag_docs newer
WHERE older.source_type = newer.source_type AND older.source_id = newer.source_id AND older.id < newer.id;
CREATE UNIQUE INDEX IF NOT EXISTS rag_docs_source_key ON rag_docs (source_type, source_id);

DO $$
BEGIN
  CREATE ROLE stocksense_rag_reader NOLOGIN;
EXCEPTION WHEN duplicate_object OR unique_violation THEN
  NULL;
END;
$$;
ALTER ROLE stocksense_rag_reader SET default_transaction_read_only = on;
ALTER ROLE stocksense_rag_reader SET statement_timeout = '5s';
GRANT USAGE ON SCHEMA public TO stocksense_rag_reader;
GRANT SELECT ON rag_docs TO stocksense_rag_reader;
GRANT SELECT (id, sku, cost_price) ON products TO stocksense_rag_reader;
GRANT SELECT (code) ON channels TO stocksense_rag_reader;
GRANT SELECT (product_id, on_hand, last_event_id) ON stock_snapshot TO stocksense_rag_reader;
GRANT SELECT (id, product_id, channel, order_id, type, quantity, unit_price, recorded_at) ON events TO stocksense_rag_reader;
GRANT SELECT (id, product_id, loser_event) ON conflicts TO stocksense_rag_reader;
COMMIT;
