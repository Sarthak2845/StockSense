-- Synthetic evaluator data for a dedicated local stack.
BEGIN;
DO $$
DECLARE
  product INT;
  winner BIGINT;
  loser BIGINT;
  reversal BIGINT;
BEGIN
  INSERT INTO products (sku, name, cost_price)
  VALUES ('RAG-EVAL-KIT', 'Assistant evaluation kit', 100)
  ON CONFLICT (sku) DO NOTHING RETURNING id INTO product;
  IF product IS NULL THEN
    RETURN;
  END IF;
  INSERT INTO events (external_event_id, product_id, type, quantity, occurred_at)
  VALUES ('rag-eval-open', product, 'restock', 4, now() - interval '1 day');
  INSERT INTO events (external_event_id, channel, product_id, type, quantity, order_id, unit_price, occurred_at)
  VALUES ('rag-eval-winner', 'amazon', product, 'sale', -1, 'AMZ-RAG-1', 150, now())
  RETURNING id INTO winner;
  INSERT INTO events (external_event_id, channel, product_id, type, quantity, order_id, unit_price, occurred_at)
  VALUES ('rag-eval-loser', 'website', product, 'sale', -1, 'WEB-4521', 140, now())
  RETURNING id INTO loser;
  INSERT INTO events (external_event_id, channel, product_id, type, quantity, order_id, caused_by, occurred_at, payload)
  VALUES ('rag-eval-reversal', 'website', product, 'cancel', 1, 'WEB-4521', winner, now(),
          '{"source":"conflict_resolution"}')
  RETURNING id INTO reversal;
  INSERT INTO stock_snapshot (product_id, on_hand, last_event_id)
  VALUES (product, 3, reversal);
  INSERT INTO conflicts (product_id, winner_event, loser_event, scores, reason)
  VALUES (product, winner, loser, jsonb_build_object('candidates', jsonb_build_array(
       jsonb_build_object('event_id', winner, 'score', 350), jsonb_build_object('event_id', loser, 'score', 60)
  )), 'The Amazon order had a higher cancellation penalty and won the last contested unit.');
  INSERT INTO drifts (product_id, channel, ours, theirs, resolved)
  VALUES (product, 'flipkart', 3, 5, false);
END;
$$;
COMMIT;
