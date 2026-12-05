-- Optional, isolated five-day replay sample for the suggestion demo.
BEGIN;
SELECT pg_advisory_xact_lock(56907003);
DO $$
DECLARE
  pid INT;
  d INT;
  day_start TIMESTAMPTZ;
  first_sale BIGINT;
  loser BIGINT;
  n INT;
  ref TEXT;
BEGIN
  INSERT INTO products (sku, name, cost_price, low_stock_at)
    VALUES ('DEMO-REPLAY', 'Replay demonstration stock', 100, 1)
    ON CONFLICT (sku) DO NOTHING RETURNING id INTO pid;
  IF pid IS NULL THEN
    RETURN;
  END IF;
  FOR d IN REVERSE 5..1 LOOP
    day_start := ((date_trunc('day', now() AT TIME ZONE 'UTC') - make_interval(days => d)) AT TIME ZONE 'UTC');
    INSERT INTO events (external_event_id, product_id, type, quantity, occurred_at, recorded_at)
      VALUES ('demo-replay-open-' || d, pid, 'restock', 2, day_start, day_start);
    ref := 'DEMO-COUNTER-' || d;
    INSERT INTO events (external_event_id, channel, product_id, type, quantity, unit_price, order_id, occurred_at, recorded_at)
      VALUES (ref, 'counter', pid, 'sale', -2, 105, ref, day_start + interval '1 minute', day_start + interval '1 minute')
      RETURNING id INTO first_sale;
    FOR n IN 1..2 LOOP
      ref := 'DEMO-AMAZON-' || d || '-' || n;
      INSERT INTO events (external_event_id, channel, product_id, type, quantity, unit_price, order_id, occurred_at, recorded_at)
        VALUES (ref, 'amazon', pid, 'sale', -1, 150, ref, day_start + interval '2 minutes', day_start + interval '2 minutes')
        RETURNING id INTO loser;
      INSERT INTO events (external_event_id, channel, product_id, type, quantity, order_id, occurred_at,
                          recorded_at, payload)
        VALUES ('demo-replay-cancel-' || loser, 'amazon', pid, 'cancel', 1, ref, day_start + interval '2 minutes',
                day_start + interval '2 minutes', jsonb_build_object('source', 'conflict_resolution', 'cancelled_event', loser));
      INSERT INTO conflicts (product_id, winner_event, loser_event, scores, reason, created_at)
        VALUES (pid, first_sale, loser, '{"synthetic":true}', 'Earlier counter order already consumed the stock.',
                day_start + interval '2 minutes');
    END LOOP;
  END LOOP;
  INSERT INTO stock_snapshot (product_id, on_hand, last_event_id)
    SELECT pid, SUM(quantity), MAX(id) FROM events WHERE product_id = pid;
END;
$$;
COMMIT;
