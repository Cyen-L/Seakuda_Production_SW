-- preflight_checks.sql
-- Run BEFORE production_db_migration.sql. Any row returned below is data that
-- would make the corresponding ALTER ... fail (PostgreSQL validates existing
-- rows when a CHECK / UNIQUE constraint is added). Run as postgres on the server:
--   sudo -u postgres psql -d production_db -f preflight_checks.sql
--
-- Zero rows in all three result sets = the migration's constraints are safe.
-- The column rename (check_time -> produced_time) is always safe.

-- 1) product: violates  CHECK (cell_count > 0)
SELECT 'product: cell_count <= 0' AS problem, id, cell_count
FROM "product"
WHERE "cell_count" <= 0;

-- 2) product: violates the upper > lower CHECKs
SELECT 'product: limit upper <= lower' AS problem, id,
       voltage_upper_limit, voltage_lower_limit,
       resistance_upper_limit, resistance_lower_limit
FROM "product"
WHERE "voltage_upper_limit" <= "voltage_lower_limit"
   OR "resistance_upper_limit" <= "resistance_lower_limit";

-- 3) part_unit: duplicate part_id blocks  UNIQUE (part_id)
SELECT 'part_unit: duplicate part_id' AS problem, part_id, count(*) AS n
FROM "part_unit"
GROUP BY "part_id"
HAVING count(*) > 1;
