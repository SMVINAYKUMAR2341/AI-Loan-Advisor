-- PostgreSQL 16. Apply once per shard as a dedicated owner.
-- Grant application roles USAGE on financial_audit and INSERT on the parent
-- only. Grant exporters SELECT on the parent. Never grant ownership or DDL.
-- Owners and superusers can bypass triggers. Use external archival for that threat.
-- Supply stable UUIDs on retry. Correct mistakes with compensating postings.
BEGIN;
CREATE SCHEMA financial_audit;
REVOKE ALL ON SCHEMA financial_audit FROM PUBLIC;

CREATE TABLE financial_audit.events (
    event_id uuid PRIMARY KEY,
    transfer_id uuid NOT NULL,
    shard_id text NOT NULL CHECK (shard_id ~ '^[A-Za-z0-9_-]{1,64}$'),
    peer_shard text NOT NULL CHECK (peer_shard ~ '^[A-Za-z0-9_-]{1,64}$'
                                   AND peer_shard <> shard_id),
    side text NOT NULL CHECK (side IN ('debit','credit')),
    amount_minor bigint NOT NULL CHECK (amount_minor > 0),
    currency text NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    occurred_at timestamptz NOT NULL CHECK (isfinite(occurred_at)),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
) PARTITION BY HASH (event_id);

CREATE INDEX ON financial_audit.events (transfer_id);
CREATE INDEX ON financial_audit.events (recorded_at);

CREATE FUNCTION financial_audit.guard_event() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        NEW.recorded_at := clock_timestamp();
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'financial audit events are append-only' USING ERRCODE = '55000';
END;
$$;

-- Row triggers propagate to leaves. TRUNCATE requires explicit leaf guards.
CREATE TRIGGER immutable_event BEFORE INSERT OR UPDATE OR DELETE
ON financial_audit.events FOR EACH ROW EXECUTE FUNCTION financial_audit.guard_event();
CREATE TRIGGER immutable_table BEFORE TRUNCATE ON financial_audit.events
FOR EACH STATEMENT EXECUTE FUNCTION financial_audit.guard_event();

-- Hashing the UUID keeps uniqueness enforceable across all eight partitions.
DO $$
DECLARE
    leaf text;
BEGIN
    FOR i IN 0..7 LOOP
        leaf := 'events_' || i;
        EXECUTE format('CREATE TABLE financial_audit.%I PARTITION OF financial_audit.events
                        FOR VALUES WITH (MODULUS 8, REMAINDER %s)', leaf, i);
        EXECUTE format('CREATE TRIGGER immutable_table BEFORE TRUNCATE ON financial_audit.%I
                        FOR EACH STATEMENT EXECUTE FUNCTION financial_audit.guard_event()', leaf);
    END LOOP;
END;
$$;
COMMIT;
