-- Run with psql -X -v ON_ERROR_STOP=1 -f validation/financial_audit_guards.sql
-- Only in an empty disposable database. The migration creates its own schema.
\ir ../database/migrations/financial_audit_events.sql
BEGIN;
DO $$
DECLARE
    leaf regclass;
    target regclass;
    stmt text;
    id uuid := gen_random_uuid();
BEGIN
    INSERT INTO financial_audit.events VALUES
        (id, gen_random_uuid(), 'east','west','debit',100,'INR',now(),'-infinity')
        RETURNING tableoid INTO leaf;
    IF (SELECT count(*) FROM pg_partition_tree('financial_audit.events') WHERE isleaf) <> 8
        OR EXISTS (SELECT FROM financial_audit.events WHERE NOT isfinite(recorded_at)) THEN
        RAISE EXCEPTION 'partition or timestamp failure';
    END IF;
    BEGIN
        INSERT INTO financial_audit.events SELECT * FROM financial_audit.events;
        RAISE EXCEPTION 'duplicate accepted';
    EXCEPTION WHEN unique_violation THEN NULL;
    END;
    FOREACH target IN ARRAY ARRAY['financial_audit.events'::regclass, leaf] LOOP
        FOREACH stmt IN ARRAY ARRAY['UPDATE %s SET amount_minor=1','DELETE FROM %s','TRUNCATE %s'] LOOP
            BEGIN
                EXECUTE format(stmt,target);
                RAISE EXCEPTION 'mutation accepted';
            EXCEPTION WHEN SQLSTATE '55000' THEN
                IF SQLERRM <> 'financial audit events are append-only' THEN RAISE; END IF;
            END;
        END LOOP;
    END LOOP;
END;
$$;
ROLLBACK;
