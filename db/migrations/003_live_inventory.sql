BEGIN;

CREATE TABLE IF NOT EXISTS channel_stock_pushes (
  product_id INT PRIMARY KEY REFERENCES products(id),
  version BIGINT NOT NULL
);
CREATE SEQUENCE IF NOT EXISTS channel_stock_version;

CREATE OR REPLACE FUNCTION notify_stock_change() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  product_sku TEXT;
  stock_version BIGINT;
  allocated BIGINT;
BEGIN
  IF NEW.last_event_id IS NULL THEN
    RETURN NEW;
  END IF;
  SELECT sku INTO product_sku FROM products WHERE id = NEW.product_id;
  SELECT COALESCE(SUM(units), 0) INTO allocated FROM allocation_rules
    WHERE active AND kind = 'reserve' AND product_id = NEW.product_id;
  stock_version := nextval('channel_stock_version');
  INSERT INTO channel_stock_pushes VALUES (NEW.product_id, stock_version)
    ON CONFLICT (product_id) DO UPDATE SET version = EXCLUDED.version;
  PERFORM pg_notify('dashboard_updates', json_build_object(
    'type', 'stock_changed', 'product_id', NEW.product_id, 'sku', product_sku,
    'on_hand', NEW.on_hand, 'available', GREATEST(NEW.on_hand - NEW.reserved - allocated, 0),
    'version', stock_version)::text);
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS stock_push ON stock_snapshot;
CREATE TRIGGER stock_push AFTER INSERT OR UPDATE ON stock_snapshot
FOR EACH ROW EXECUTE FUNCTION notify_stock_change();

CREATE OR REPLACE FUNCTION notify_dashboard_record() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  PERFORM pg_notify('dashboard_updates', json_build_object(
    'type', TG_ARGV[0], 'id', NEW.id)::text);
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS dashboard_conflict ON conflicts;
CREATE TRIGGER dashboard_conflict AFTER INSERT ON conflicts
FOR EACH ROW EXECUTE FUNCTION notify_dashboard_record('conflict');
DROP TRIGGER IF EXISTS dashboard_drift ON drifts;
CREATE TRIGGER dashboard_drift AFTER INSERT OR UPDATE ON drifts
FOR EACH ROW EXECUTE FUNCTION notify_dashboard_record('drift');
DROP TRIGGER IF EXISTS dashboard_suggestion ON suggestions;
CREATE TRIGGER dashboard_suggestion AFTER INSERT OR UPDATE ON suggestions
FOR EACH ROW EXECUTE FUNCTION notify_dashboard_record('suggestion');

INSERT INTO channel_stock_pushes
SELECT product_id, nextval('channel_stock_version') FROM stock_snapshot WHERE last_event_id IS NOT NULL
ON CONFLICT (product_id) DO NOTHING;

COMMIT;
