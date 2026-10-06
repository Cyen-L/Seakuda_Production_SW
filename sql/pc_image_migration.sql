-- pc_image_migration.sql
-- Moves PC images out of pc_result into a dedicated table so the main table
-- stops bloating (measured: ~43 KB/image, pc_result was ~99% of the DB size).
--
-- Run as postgres on the server, AFTER optimize_schema.sql
-- (pc_result.id must already be BIGINT so pc_image.pc_result_id matches):
--   sudo -u postgres psql -d production_db -f pc_image_migration.sql
--
-- Phase 1 is non-breaking: it only creates + copies. The old column is kept so
-- the current application keeps working.
-- Phase 2 (destructive) drops pc_result.image_bytes: run it ONLY after the
-- API/Agent has been switched to read/write pc_image.

-- ===================== Phase 1: create + copy (safe) =====================
BEGIN;

CREATE TABLE IF NOT EXISTS "pc_image" (
    "pc_result_id" BIGINT NOT NULL,
    "image_bytes" BYTEA,
    PRIMARY KEY ("pc_result_id"),
    CONSTRAINT "fk_pc_image_pc_result"
        FOREIGN KEY ("pc_result_id") REFERENCES "pc_result"("id")
        ON UPDATE CASCADE ON DELETE CASCADE
);

INSERT INTO "pc_image" ("pc_result_id", "image_bytes")
SELECT "id", "image_bytes"
FROM "pc_result"
WHERE "image_bytes" IS NOT NULL
ON CONFLICT ("pc_result_id") DO NOTHING;

GRANT SELECT, INSERT, UPDATE, DELETE ON "pc_image" TO "seakuda";

COMMIT;

-- Verify copy landed before moving on:
--   SELECT (SELECT count(*) FROM pc_result WHERE image_bytes IS NOT NULL) AS src,
--          (SELECT count(*) FROM pc_image)                              AS dst;
--   -- src must equal dst

-- ===================== Phase 2: drop old column (LATER) ==================
-- Run ONLY after the application uses pc_image. Destructive and irreversible.
--
--   BEGIN;
--   ALTER TABLE "pc_result" DROP COLUMN "image_bytes";
--   COMMIT;
