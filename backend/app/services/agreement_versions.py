"""PostgreSQL storage for immutable agreements and the active-only compatibility view."""
from sqlalchemy import text


async def install(conn):
    # Runs under the schema patch advisory lock. Existing artifact FKs and signed
    # row protection stay attached to the original relation through the rename.
    if await conn.scalar(text("SELECT to_regclass('public.loan_agreement_versions') IS NOT NULL")):
        if not await conn.scalar(text("""
            SELECT EXISTS (SELECT FROM pg_class WHERE oid='public.loan_agreements'::regclass
                           AND relkind='v') AND to_regclass('public.agreement_supersessions') IS NOT NULL
        """)):
            raise RuntimeError("Incomplete agreement version migration")
        await protect_manifest(conn)
        return
    await conn.execute(text("ALTER TABLE public.loan_agreements RENAME TO loan_agreement_versions"))
    await conn.execute(text("""
        CREATE TABLE public.agreement_supersessions (
            agreement_id uuid PRIMARY KEY REFERENCES public.loan_agreement_versions(id),
            application_id uuid NOT NULL REFERENCES public.loan_applications(id),
            offer_version integer NOT NULL CHECK (offer_version > 0),
            officer_id uuid NOT NULL REFERENCES public.admin_users(id),
            superseded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            pdf_sha256 varchar(64) NOT NULL,
            UNIQUE(application_id, offer_version)
        )
    """))
    # Retain a database uniqueness constraint even for racing draft inserts.
    await conn.execute(text("""
        CREATE TABLE public.active_agreement_slots (
            application_id uuid PRIMARY KEY,
            agreement_id uuid UNIQUE NOT NULL REFERENCES public.loan_agreement_versions(id) ON DELETE CASCADE
        )
    """))
    await conn.execute(text("""
        INSERT INTO public.active_agreement_slots SELECT application_id, id FROM public.loan_agreement_versions
    """))
    await conn.execute(text("""
        DO $$
        DECLARE idx record;
        BEGIN
          FOR idx IN
            SELECT i.indexrelid::regclass AS name, c.conname
            FROM pg_index i JOIN pg_attribute a ON a.attrelid=i.indrelid AND a.attname='application_id'
            LEFT JOIN pg_constraint c ON c.conindid=i.indexrelid AND c.conrelid=i.indrelid
            WHERE i.indrelid='public.loan_agreement_versions'::regclass AND i.indisunique
              AND i.indnkeyatts=1 AND i.indkey[0]=a.attnum AND i.indpred IS NULL
          LOOP
            IF idx.conname IS NULL THEN
              EXECUTE format('DROP INDEX %s',idx.name);
            ELSE
              EXECUTE format('ALTER TABLE public.loan_agreement_versions DROP CONSTRAINT %I',idx.conname);
            END IF;
          END LOOP;
        END $$
    """))
    await conn.execute(text("""
        CREATE INDEX ix_agreement_history_application ON public.loan_agreement_versions(application_id)
    """))
    await conn.execute(text("""
        CREATE VIEW public.loan_agreements AS
        SELECT v.* FROM public.loan_agreement_versions v
        WHERE NOT EXISTS (SELECT FROM public.agreement_supersessions h WHERE h.agreement_id=v.id)
        WITH LOCAL CHECK OPTION
    """))
    await conn.execute(text("""
        CREATE FUNCTION public.claim_agreement_slot() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          INSERT INTO public.active_agreement_slots VALUES (NEW.application_id, NEW.id);
          RETURN NEW;
        END $$
    """))
    await conn.execute(text("""
        CREATE TRIGGER claim_agreement AFTER INSERT ON public.loan_agreement_versions
        FOR EACH ROW EXECUTE FUNCTION public.claim_agreement_slot()
    """))
    await conn.execute(text("""
        CREATE FUNCTION public.retire_agreement() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          PERFORM 1 FROM public.loan_applications WHERE id=NEW.application_id
            AND lifecycle_status='AGREEMENT_SIGNED' FOR UPDATE;
          IF NOT FOUND OR EXISTS (SELECT FROM public.disbursements WHERE application_id=NEW.application_id
                                    AND status IS DISTINCT FROM 'FAILED')
            OR EXISTS (SELECT FROM public.sandbox_payment_attempts WHERE application_id=NEW.application_id
                       AND kind='PAYOUT' AND (reservation IS NOT NULL OR status IS DISTINCT FROM 'FAILED'))
          THEN RAISE EXCEPTION 'Agreement cannot be revised during or after payout'; END IF;
          DELETE FROM public.active_agreement_slots s USING public.loan_agreement_versions v,
            public.agreement_artifacts a
          WHERE s.application_id=NEW.application_id AND s.agreement_id=NEW.agreement_id
            AND v.id=s.agreement_id AND v.application_id=s.application_id AND v.status='SIGNED'
            AND v.consent_given AND v.signed_at IS NOT NULL AND a.agreement_id=v.id
            AND a.application_id=v.application_id AND a.pdf_sha256=NEW.pdf_sha256;
          IF NOT FOUND THEN RAISE EXCEPTION 'Invalid agreement supersession'; END IF;
          RETURN NEW;
        END $$
    """))
    await conn.execute(text("""
        CREATE TRIGGER retire_signed AFTER INSERT ON public.agreement_supersessions
        FOR EACH ROW EXECUTE FUNCTION public.retire_agreement()
    """))
    await conn.execute(text("""
        CREATE TRIGGER immutable_supersession BEFORE UPDATE OR DELETE ON public.agreement_supersessions
        FOR EACH ROW EXECUTE FUNCTION public.reject_agreement_artifact_mutation()
    """))
    await conn.execute(text("""
        CREATE TRIGGER preserve_signed BEFORE DELETE ON public.loan_agreement_versions
        FOR EACH ROW WHEN (OLD.status='SIGNED' OR OLD.consent_given OR OLD.signed_at IS NOT NULL)
        EXECUTE FUNCTION public.reject_agreement_artifact_mutation()
    """))
    await conn.execute(text("""
        CREATE TRIGGER preserve_agreement_owner BEFORE UPDATE OF id, application_id, user_id
        ON public.loan_agreement_versions FOR EACH ROW
        EXECUTE FUNCTION public.reject_agreement_artifact_mutation()
    """))


    await protect_manifest(conn)


async def protect_manifest(conn):
    # A manifest may contain a guest signature. Freeze it with the parent.
    await conn.execute(text("""
        CREATE OR REPLACE FUNCTION public.guard_retired_manifest() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF EXISTS (SELECT FROM public.agreement_supersessions WHERE agreement_id=OLD.agreement_id)
          THEN RAISE EXCEPTION 'Superseded agreement manifest is immutable'; END IF;
          IF TG_OP='DELETE' THEN RETURN OLD; END IF;
          RETURN NEW;
        END $$
    """))
    await conn.execute(text("""
        DO $$ BEGIN
          IF NOT EXISTS (SELECT FROM pg_trigger WHERE tgrelid='public.instrument_plans'::regclass
                         AND tgname='preserve_retired_manifest') THEN
            CREATE TRIGGER preserve_retired_manifest BEFORE UPDATE OR DELETE ON public.instrument_plans
            FOR EACH ROW EXECUTE FUNCTION public.guard_retired_manifest();
          END IF;
        END $$
    """))


async def supersede(db, loan, row, case, agreement, admin):
    """Retire only a verified active signature, inside the locked override transaction."""
    from hashlib import sha256
    from cryptography.fernet import InvalidToken
    from fastapi import HTTPException
    from sqlalchemy import select
    from app import lifecycle, models
    from app.core.crypto import open_document
    from app.services import agreement_evidence, instruments, offers, underwriting as uw
    from app.term_packet import CONSENT

    uw.require(db.get_bind().dialect.name == "postgresql" and agreement
               and agreement.application_id == loan.id and agreement.user_id == loan.user_id
               and agreement.status == "SIGNED" and agreement.agreement_version == "v4.3"
               and agreement.signed_at and agreement.consent_given is True
               and agreement.consent_checkbox_text == f"{CONSENT} Agreement ID {agreement.id}.",
               "Signed agreement requires manual reconciliation")
    offer = offers.accepted(loan, case, agreement)
    uw.require(offer.get("agreement_sha256") and "issued_participants" in case,
               "Cannot revise an unbound historical agreement")
    uw.require_disclosures(case)
    await offers.unreserved(db, loan)
    artifacts = (await db.scalars(select(models.AgreementArtifact).where(
        offers.active_artifacts(db, loan)).with_for_update())).all()
    uw.require(len(artifacts) == 1 and artifacts[0].agreement_id == agreement.id,
               "Missing or conflicting signed files")
    artifact = artifacts[0]
    uw.require(artifact.signature_png and artifact.pdf_bytes, "Missing signed evidence")
    try:
        pdf = open_document(artifact.pdf_bytes)
        ink = open_document(artifact.signature_png)
        uw.require(pdf.startswith(b"%PDF-") and sha256(pdf).hexdigest() == artifact.pdf_sha256
                   and ink.startswith(b"\x89PNG\r\n\x1a\n"), "Signed file integrity check failed")
        final = await db.get(models.CountersignedAgreement, agreement.id)
        if final:
            uw.require(final.borrower_sha256 == artifact.pdf_sha256, "Countersignature mismatch")
            await agreement_evidence.final_copy(db, agreement.id)
        plan = instruments.read(await db.get(models.InstrumentPlan, agreement.id))
        if plan is not None:
            uw.require(plan["agreement"] == str(agreement.id) and plan["master_sha"] == artifact.pdf_sha256,
                       "Instrument manifest mismatch")
            for entry in plan["entries"].values():
                if entry.get("artifact"):
                    await instruments.file_bytes(db, agreement, entry)
        else:
            uw.require(not await db.scalar(select(models.InstrumentArtifact.id).where(
                models.InstrumentArtifact.agreement_id == agreement.id)), "Missing instrument manifest")
    except (InvalidToken, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(409, "Signed evidence cannot be verified") from exc

    tracking = await db.scalar(select(models.KYCStatusTracking).where(
        models.KYCStatusTracking.application_id == loan.id).with_for_update())
    uw.require(tracking and tracking.user_id == loan.user_id and tracking.step_3_agreement == "COMPLETED",
               "Inconsistent agreement tracking")
    await db.execute(text("""
        INSERT INTO public.agreement_supersessions
          (agreement_id, application_id, offer_version, officer_id, pdf_sha256)
        VALUES (:agreement, :loan, :version, :actor, :digest)
    """), dict(agreement=agreement.id, loan=loan.id, version=offer["version"],
               actor=admin.id, digest=artifact.pdf_sha256))
    tracking.step_3_agreement = "NOT_STARTED"
    tracking.can_proceed_to_disbursement = False
    tracking.completed_at = None
    tracking.overall_status = "IN_PROGRESS"
    uw.save(db, row, case, admin.id, "SignedAgreementSuperseded", str(agreement.id))
    await lifecycle._append(db, loan, lifecycle.AGREEMENT_SIGNED, lifecycle.KYC_VERIFIED,
                            actor_type="admin", actor_id=admin.id, event_type="OFFER_REVISED",
                            reason="New acceptance and signatures required",
                            details={"id": str(agreement.id), "version": offer["version"],
                                     "pdf_sha256": artifact.pdf_sha256}, audit_action=None)
    await db.flush()
