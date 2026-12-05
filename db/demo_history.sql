-- Optional demo history: 14 days of one-unit sales across all four channels.
-- Gives profit, top customers, 7-day sales speed and time travel something to show.
-- Each product first gets a restock dated 15 days ago equal to its later sales, so
-- current stock is unchanged and stock never goes below zero at any past moment.
-- Safe to run twice: it stops if the history is already there.
BEGIN;
SELECT pg_advisory_xact_lock(56907005);
DO $$
DECLARE
  item RECORD;
BEGIN
  IF EXISTS (SELECT 1 FROM events WHERE external_event_id LIKE 'demo-history-%') THEN
    RETURN;
  END IF;
  FOR item IN
    SELECT p.id, p.sku, p.cost_price, d.per_day
    FROM products p JOIN (VALUES
      ('TIN-6IN', 1), ('TIN-LOAF', 1), ('TIN-MUFFIN', 1), ('KIT-CUPCAKE', 2), ('KIT-BREAD', 2),
      ('NOZ-SET24', 2), ('BAG-PIPE50', 3), ('MAT-SILI', 1), ('BOX-CAKE10', 2)
    ) AS d(sku, per_day) ON d.sku = p.sku
    ORDER BY p.id
  LOOP
    INSERT INTO events (external_event_id, channel, product_id, type, quantity, occurred_at, recorded_at, payload)
    VALUES ('demo-history-restock-' || item.sku, NULL, item.id, 'restock', 14 * item.per_day,
            date_trunc('day', now()) - interval '15 days' + interval '9 hours',
            date_trunc('day', now()) - interval '15 days' + interval '9 hours',
            jsonb_build_object('source', 'demo', 'note', 'supplier delivery (demo history)'));

    INSERT INTO events (external_event_id, channel, product_id, type, quantity, unit_price, order_id,
                        customer_id, occurred_at, recorded_at, payload)
    SELECT 'demo-history-' || item.sku || '-' || s.day || '-' || s.n, s.channel, item.id, 'sale', -1,
           round(item.cost_price * s.markup, 2),
           s.prefix || '-H' || lpad(s.day::text, 2, '0') || lpad(s.n::text, 2, '0') || '-' || item.id,
           (SELECT c.id FROM customers c WHERE c.channel = s.channel
            ORDER BY md5(c.id || '-' || s.day || '-' || s.n || '-' || item.id) LIMIT 1),
           s.at, s.at, jsonb_build_object('source', 'demo')
    FROM (
      SELECT g.day, u.n, ch.channel, ch.prefix, ch.markup,
             date_trunc('day', now()) - make_interval(days => g.day)
               + make_interval(hours => 9 + (g.day * 3 + u.n * 5 + item.id) % 11, mins => (u.n * 17 + item.id) % 60) AS at
      FROM generate_series(1, 14) AS g(day)
      CROSS JOIN generate_series(1, item.per_day) AS u(n)
      CROSS JOIN LATERAL (
        SELECT (ARRAY['amazon', 'flipkart', 'website', 'counter'])[((g.day + u.n + item.id) % 4) + 1] AS channel,
               (ARRAY['AMZ', 'FK', 'WEB', 'POS'])[((g.day + u.n + item.id) % 4) + 1] AS prefix,
               (ARRAY[1.6, 1.45, 1.8, 1.7])[((g.day + u.n + item.id) % 4) + 1] AS markup
      ) ch
    ) s;
  END LOOP;
END;
$$;
COMMIT;
