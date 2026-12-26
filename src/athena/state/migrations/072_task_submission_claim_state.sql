-- AVI-R90-004: explicit ownership state for submission reservations.
--
-- Before this migration a reservation was only an (admitted, task_id) pair:
-- a duplicate whose bounded wait timed out could not distinguish "the owner
-- is still admitting" from "the owner died" and took over admission on
-- timeout alone. A wait timeout is NOT proof of death, so multiple waiting
-- duplicates could all time out and all submit.
--
-- The binding row gains the durable claim state:
--   claim_state:     'reserved' (owner holds exclusive admission; task row
--                    may or may not exist yet)
--                    'admitted' (task durably created and confirmed)
--                    'reconciliation-required' (creation outcome UNKNOWN or
--                    task row exists while the binding is unadmitted:
--                    recovery adopts/reconciles, never re-creates)
--   claim_generation: monotonic fencing token. Only a transactional
--                    compare-and-swap
--                      UPDATE ... SET claim_generation = claim_generation + 1
--                      WHERE ... AND claim_generation = <observed>
--                             AND admitted = 0 AND claim_state = 'reserved'
--                    may transfer the exclusive admission right, and only
--                    the CAS winner may resume the interrupted admission
--                    under the SAME reserved task id.
--
-- A timeout never advances claim_state: takeover is reachable ONLY through
-- the explicit reconciliation entrypoint, never via a duplicate's wait
-- timeout (no general distributed-lock framework; the fencing IS the CAS).

ALTER TABLE task_submission_bindings ADD COLUMN claim_state TEXT NOT NULL
    DEFAULT 'reserved'
    CHECK (claim_state IN ('reserved', 'admitted', 'reconciliation-required'));
ALTER TABLE task_submission_bindings ADD COLUMN claim_generation INTEGER NOT NULL DEFAULT 0;

-- Existing rows: admitted bindings record work that EXISTS; unadmitted
-- rows are reservations that were awaiting (or lost) their admission.
UPDATE task_submission_bindings SET claim_state = 'admitted' WHERE admitted = 1;
UPDATE task_submission_bindings SET claim_state = 'reserved' WHERE admitted = 0;
