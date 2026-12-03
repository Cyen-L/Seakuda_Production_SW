-- schema.sql - the whole production schema, generated from the live database.
--
-- DO NOT EDIT BY HAND. Regenerate it with db/sql/regenerate_schema.py after a migration
-- changes the structure, and commit it with that migration.
--
-- It is the shape to build a fresh database from:
--
--   psql -d production_db -f db/sql/schema.sql
--   psql -d production_db -f db/sql/seed_master_data.sql     (the catalogue it needs)
--   psql -d production_db -f db/sql/grant_app_privileges.sql
--
-- Owner and privileges are deliberately absent, and the legacy_* tables are left out: they
-- only exist in production so the item/composition migration can be undone. README.md
-- section 4 explains each table; db/sql/README.md has the short version of the rebuild.

--
-- PostgreSQL database dump
--


-- Dumped from database version 18.6 (Ubuntu 18.6-0ubuntu0.26.04.1)
-- Dumped by pg_dump version 18.4

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET transaction_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: pg_stat_statements; Type: EXTENSION; Schema: -; Owner: -
--

CREATE EXTENSION IF NOT EXISTS pg_stat_statements WITH SCHEMA public;


--
-- Name: EXTENSION pg_stat_statements; Type: COMMENT; Schema: -; Owner: -
--

COMMENT ON EXTENSION pg_stat_statements IS 'track planning and execution statistics of all SQL statements executed';


SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: battery_spec; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.battery_spec (
    model_id character varying(255) NOT NULL,
    kind character varying(16) DEFAULT 'battery'::character varying NOT NULL,
    cell_count integer NOT NULL,
    voltage_upper_limit numeric NOT NULL,
    voltage_lower_limit numeric NOT NULL,
    resistance_upper_limit numeric NOT NULL,
    resistance_lower_limit numeric NOT NULL,
    holding_duration numeric NOT NULL,
    voltage_range_threshold numeric NOT NULL,
    resistance_range_threshold numeric NOT NULL,
    CONSTRAINT battery_spec_cell_count_check CHECK ((cell_count > 0)),
    CONSTRAINT battery_spec_kind_check CHECK (((kind)::text = 'battery'::text)),
    CONSTRAINT ck_battery_spec_resistance CHECK ((resistance_upper_limit > resistance_lower_limit)),
    CONSTRAINT ck_battery_spec_voltage CHECK ((voltage_upper_limit > voltage_lower_limit))
);


--
-- Name: bom_line; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bom_line (
    parent_model_id character varying(255) NOT NULL,
    component_model_id character varying(255) NOT NULL,
    quantity integer NOT NULL,
    CONSTRAINT bom_line_quantity_check CHECK ((quantity > 0)),
    CONSTRAINT ck_bom_line_not_self CHECK (((parent_model_id)::text <> (component_model_id)::text))
);


--
-- Name: bs_result; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bs_result (
    id bigint CONSTRAINT bs_result_id_not_null1 NOT NULL,
    employee_id character varying(255),
    battery_id character varying(255) NOT NULL,
    produced_time timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    voltage numeric(10,4)[],
    voltage_max numeric(10,4),
    voltage_min numeric(10,4),
    voltage_mean numeric(10,4),
    voltage_range numeric(10,4),
    resistance numeric(10,4)[],
    resistance_max numeric(10,4),
    resistance_min numeric(10,4),
    resistance_mean numeric(10,4),
    resistance_range numeric(10,4),
    produced_on date GENERATED ALWAYS AS (((produced_time AT TIME ZONE 'Asia/Kuala_Lumpur'::text))::date) STORED,
    revision_ver integer
);


--
-- Name: COLUMN bs_result.battery_id; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.bs_result.battery_id IS 'item.serial of the battery that was sorted.';


--
-- Name: COLUMN bs_result.voltage; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.bs_result.voltage IS 'Per-cell voltages, one per cell (see battery_spec.cell_count). NULL means this row
     carries no per-cell data - 20 historical rows as of 2026-10-07. The row still means the
     battery went through BS: BS has no verdict, the row itself is the evidence, and PC
     checks for its existence. Do not delete such a row.';


--
-- Name: COLUMN bs_result.resistance; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.bs_result.resistance IS 'Per-cell resistances. NULL exactly when voltage is NULL, and for the same reason: the
     row records that the battery passed BS without per-cell values.';


--
-- Name: COLUMN bs_result.produced_on; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.bs_result.produced_on IS 'Local production date. Group daily reports by this, not by produced_time::date - the answer must not depend on the session timezone of whoever is asking.';


--
-- Name: COLUMN bs_result.revision_ver; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.bs_result.revision_ver IS 'The number of the revision this run was made under (public.revision.ver, for this table''s station - the ledger is keyed by (station, ver), so join with the station spelled out). NULL means the row was written before revision tracking existed (2026-10-20) - not an unknown revision: the stations refuse to start a test until their config.ini names one. Deliberately not a foreign key: BS and HP queue results while the database is unreachable, and an unregistered version must not make a measured result impossible to store.';


--
-- Name: bs_result_id_seq1; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.bs_result ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.bs_result_id_seq1
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: composition; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.composition (
    id bigint NOT NULL,
    parent_item_id bigint NOT NULL,
    component_item_id bigint NOT NULL,
    installed_at timestamp with time zone NOT NULL,
    installed_by character varying(255),
    removed_at timestamp with time zone,
    removed_by character varying(255),
    CONSTRAINT ck_composition_not_self CHECK ((parent_item_id <> component_item_id)),
    CONSTRAINT ck_composition_window CHECK (((removed_at IS NULL) OR (removed_at >= installed_at)))
);


--
-- Name: TABLE composition; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.composition IS 'What is inside what, with time: one row per install. removed_at closes the row when the component comes out, so history is kept and a component can be used again.';


--
-- Name: COLUMN composition.removed_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.composition.removed_at IS 'NULL while the component is still in the parent. uq_composition_live keeps a component in at most one parent at a time.';


--
-- Name: composition_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.composition ALTER COLUMN id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.composition_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: employee; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.employee (
    id character varying(255) CONSTRAINT employee_id_not_null1 NOT NULL,
    name character varying(255),
    bs_access boolean,
    pc_access boolean,
    wd_access boolean,
    bc_access boolean,
    ft_access boolean,
    active boolean DEFAULT true NOT NULL,
    hp_access boolean
);


--
-- Name: COLUMN employee.ft_access; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.employee.ft_access IS 'May this operator run the Functional Test station (FT)? NULL/FALSE means no; only TRUE grants it.';


--
-- Name: COLUMN employee.hp_access; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.employee.hp_access IS 'May this operator run the HiPot station (SkSB_HP)? NULL/FALSE means no; only TRUE grants it.';


--
-- Name: ft_detail; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ft_detail (
    ft_result_id bigint NOT NULL,
    step integer NOT NULL,
    tested_at timestamp with time zone,
    device character varying(255),
    action character varying(255),
    command character varying(255),
    result character varying(255),
    measurement_items character varying(255),
    measurement_values character varying(255),
    measurement_units character varying(255),
    lower_limits character varying(255),
    upper_limits character varying(255),
    response text,
    info character varying(255),
    test_item character varying(255),
    test_description character varying(255)
);


--
-- Name: TABLE ft_detail; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.ft_detail IS 'One row per step of an FT run: the tester''s own log line, one column per field of its report. The measurement columns are text because a step may name several values ("items"/"values" hold comma or semicolon separated lists), and the tester writes some of them as it formatted them (e.g. 4.505972E+01).';


--
-- Name: COLUMN ft_detail.step; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.ft_detail.step IS 'The tester''s step number. Unique within a run, but not consecutive - it reserves blocks (999, 2002, 4443 ...) for steps it inserts later.';


--
-- Name: COLUMN ft_detail.tested_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.ft_detail.tested_at IS 'When the tester ran this step. timestamptz like every other timestamp column; the station writes local wall-clock time.';


--
-- Name: COLUMN ft_detail.result; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.ft_detail.result IS 'This step''s verdict as the tester wrote it: PASS, FAIL or N/A (no pass criteria).';


--
-- Name: COLUMN ft_detail.measurement_items; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.ft_detail.measurement_items IS 'Name(s) of what was measured; several names are separated by ";".';


--
-- Name: COLUMN ft_detail.measurement_values; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.ft_detail.measurement_values IS 'The measured value(s), matching measurement_items one for one; text, because a step can report several.';


--
-- Name: COLUMN ft_detail.measurement_units; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.ft_detail.measurement_units IS 'Unit(s) of measurement_values, matching it one for one.';


--
-- Name: COLUMN ft_detail.response; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.ft_detail.response IS 'What the instrument answered, as the tester logged it. text, because a firmware-programming step returns the programmer''s full console log (a few KB) rather than one line.';


--
-- Name: ft_result; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ft_result (
    id bigint NOT NULL,
    employee_id character varying(255),
    item_id bigint NOT NULL,
    test_type character varying(255),
    produced_time timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    pass boolean DEFAULT false NOT NULL,
    produced_on date GENERATED ALWAYS AS (((produced_time AT TIME ZONE 'Asia/Kuala_Lumpur'::text))::date) STORED,
    revision_ver integer
);


--
-- Name: TABLE ft_result; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.ft_result IS 'One Functional Test run on a unit: overall PASS/FAIL with who, when and what kind of test. A unit may be tested again (re-test after repair), so item_id is not unique - the key is (item_id, produced_time). Steps are in ft_detail.';


--
-- Name: COLUMN ft_result.item_id; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.ft_result.item_id IS 'item.id of the unit under test. The FT tester prints its own serial, and for some models that number is mangled, so the link is the item row rather than item.serial.';


--
-- Name: COLUMN ft_result.test_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.ft_result.test_type IS 'What kind of test this run was: PCBA (a board) or Functional (a finished unit).';


--
-- Name: COLUMN ft_result.produced_on; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.ft_result.produced_on IS 'Local production date; group daily reports by this, not by produced_time::date.';


--
-- Name: COLUMN ft_result.revision_ver; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.ft_result.revision_ver IS 'The number of the revision this run was made under (public.revision.ver, for this table''s station - the ledger is keyed by (station, ver), so join with the station spelled out). NULL means the row was written before revision tracking existed (2026-10-20) - not an unknown revision: the stations refuse to start a test until their config.ini names one. Deliberately not a foreign key: BS and HP queue results while the database is unreachable, and an unregistered version must not make a measured result impossible to store.';


--
-- Name: ft_result_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.ft_result ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.ft_result_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: hp_detail; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.hp_detail (
    hp_result_id bigint NOT NULL,
    step integer NOT NULL,
    test_kind character varying(8) NOT NULL,
    set_value numeric(10,4),
    high_limit numeric(10,4),
    test_time numeric(6,2),
    measured_value numeric(12,4),
    pass boolean,
    CONSTRAINT ck_hp_detail_test_kind CHECK (((test_kind)::text = ANY ((ARRAY['ACW'::character varying, 'DCW'::character varying, 'GB'::character varying])::text[])))
);


--
-- Name: TABLE hp_detail; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.hp_detail IS 'One row per HiPot step. ACW = AC withstand (high voltage), DCW = DC withstand, GB = ground bond (earth continuity); ck_hp_detail_test_kind holds the list. Units differ by kind, see the column notes.';


--
-- Name: COLUMN hp_detail.test_kind; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.hp_detail.test_kind IS 'ACW (AC withstand), DCW (DC withstand) or GB (ground bond).';


--
-- Name: COLUMN hp_detail.set_value; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.hp_detail.set_value IS 'ACW/DCW: applied voltage in kV. GB: applied current in A.';


--
-- Name: COLUMN hp_detail.high_limit; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.hp_detail.high_limit IS 'ACW/DCW: leakage-current high limit in mA. GB: resistance high limit in mΩ.';


--
-- Name: COLUMN hp_detail.test_time; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.hp_detail.test_time IS 'Test duration in seconds.';


--
-- Name: COLUMN hp_detail.measured_value; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.hp_detail.measured_value IS 'ACW/DCW: measured leakage current in mA. GB: measured ground resistance in mΩ.';


--
-- Name: COLUMN hp_detail.pass; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.hp_detail.pass IS 'This step''s verdict; NULL when the tester gave no reading.';


--
-- Name: hp_result; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.hp_result (
    id bigint NOT NULL,
    employee_id character varying(255),
    product_serial character varying(255) NOT NULL,
    produced_time timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    pass boolean DEFAULT false NOT NULL,
    produced_on date GENERATED ALWAYS AS (((produced_time AT TIME ZONE 'Asia/Kuala_Lumpur'::text))::date) STORED,
    revision_ver integer
);


--
-- Name: TABLE hp_result; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.hp_result IS 'One HiPot test run on a finished product: overall PASS/FAIL with who and when. A product may be tested again (re-test after repair), so product_serial is not unique - the key is (product_serial, produced_time). Steps are in hp_detail.';


--
-- Name: COLUMN hp_result.product_serial; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.hp_result.product_serial IS 'item.serial of the product under test (20 digits, assigned by BC).';


--
-- Name: COLUMN hp_result.produced_on; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.hp_result.produced_on IS 'Local production date; group daily reports by this, not by produced_time::date.';


--
-- Name: COLUMN hp_result.revision_ver; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.hp_result.revision_ver IS 'The number of the revision this run was made under (public.revision.ver, for this table''s station - the ledger is keyed by (station, ver), so join with the station spelled out). NULL means the row was written before revision tracking existed (2026-10-20) - not an unknown revision: the stations refuse to start a test until their config.ini names one. Deliberately not a foreign key: BS and HP queue results while the database is unreachable, and an unregistered version must not make a measured result impossible to store.';


--
-- Name: hp_result_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.hp_result ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.hp_result_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: item; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.item (
    id bigint NOT NULL,
    serial character varying(255) NOT NULL,
    model_id character varying(255) NOT NULL,
    work_order_id character varying(255),
    registered_at timestamp with time zone DEFAULT now() NOT NULL,
    registered_by character varying(255),
    registered_on date GENERATED ALWAYS AS (((registered_at AT TIME ZONE 'Asia/Kuala_Lumpur'::text))::date) STORED
);


--
-- Name: TABLE item; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.item IS 'Every barcoded thing: a part instance, a battery, a product. One row per physical thing, whatever station registered it.';


--
-- Name: COLUMN item.serial; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.item.serial IS 'The scanned or printed barcode: <model id><date><running>, digits only. The model kind says what this row is (model.kind).';


--
-- Name: COLUMN item.work_order_id; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.item.work_order_id IS 'The work order this item is being built for. NULL for a bought-in part.';


--
-- Name: COLUMN item.registered_on; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.item.registered_on IS 'Local date the item was registered (BS for a battery, BC for a product).';


--
-- Name: item_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.item ALTER COLUMN id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.item_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: model; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.model (
    id character varying(255) NOT NULL,
    name character varying(255) NOT NULL,
    kind character varying(16) NOT NULL,
    CONSTRAINT ck_model_kind CHECK (((kind)::text = ANY ((ARRAY['part'::character varying, 'battery'::character varying, 'product'::character varying])::text[])))
);


--
-- Name: model_battery; Type: VIEW; Schema: public; Owner: -
--

CREATE VIEW public.model_battery AS
 WITH RECURSIVE reach(model_id, battery_model_id) AS (
         SELECT b.parent_model_id,
            b.component_model_id
           FROM (public.bom_line b
             JOIN public.model c ON (((c.id)::text = (b.component_model_id)::text)))
          WHERE ((c.kind)::text = 'battery'::text)
        UNION
         SELECT b.parent_model_id,
            r.battery_model_id
           FROM (reach r
             JOIN public.bom_line b ON (((b.component_model_id)::text = (r.model_id)::text)))
        )
 SELECT model_id,
    battery_model_id
   FROM reach;


--
-- Name: VIEW model_battery; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON VIEW public.model_battery IS 'Which battery model each model ends up holding, through its sub-assemblies: 901050 UPS -> 170000 BUB40-30 goes through 905051 BUB. A model with no battery under it has no row, and a model reaches at most one battery - a product is built from one.';


--
-- Name: ops_backup_health; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ops_backup_health (
    ts timestamp with time zone DEFAULT now() NOT NULL,
    dump_age_h numeric(8,2),
    base_age_d numeric(8,2),
    pending_wal integer,
    disk_free_pct numeric(5,2),
    restore_result text,
    detail text,
    CONSTRAINT ops_backup_health_restore_result_check CHECK ((restore_result = ANY (ARRAY['PASS'::text, 'FAIL'::text])))
);


--
-- Name: ops_host_state; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ops_host_state (
    ip inet NOT NULL,
    ping_ok boolean NOT NULL,
    rtt_ms integer,
    checked_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: ops_metrics; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ops_metrics (
    ts timestamp with time zone DEFAULT now() NOT NULL,
    connections integer,
    cache_hit_pct numeric(6,2),
    archived_count bigint,
    failed_count bigint,
    db_size_bytes bigint,
    bs_rows bigint,
    pc_rows bigint,
    wd_rows bigint,
    wd_detail_rows bigint,
    ft_rows bigint
);


--
-- Name: ops_os_metrics; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ops_os_metrics (
    ts timestamp with time zone DEFAULT now() NOT NULL,
    disk_free_pct numeric(5,2),
    mem_available_mb bigint,
    load1 numeric(6,2),
    load5 numeric(6,2),
    load15 numeric(6,2)
);


--
-- Name: ops_query_calls; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ops_query_calls (
    ts timestamp with time zone DEFAULT now() NOT NULL,
    station_id text NOT NULL,
    calls_read bigint NOT NULL,
    calls_write bigint NOT NULL
);


--
-- Name: ops_station_state; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ops_station_state (
    station_id text NOT NULL,
    ip inet NOT NULL,
    ping_ok boolean NOT NULL,
    rtt_ms integer,
    checked_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: pc_image; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.pc_image (
    pc_result_id bigint NOT NULL,
    image_bytes bytea
);


--
-- Name: pc_result; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.pc_result (
    id bigint CONSTRAINT pc_result_id_not_null1 NOT NULL,
    employee_id character varying(255),
    battery_id character varying(255) NOT NULL,
    produced_time timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    force_pass boolean DEFAULT false CONSTRAINT pc_result_force_pass_not_null1 NOT NULL,
    produced_on date GENERATED ALWAYS AS (((produced_time AT TIME ZONE 'Asia/Kuala_Lumpur'::text))::date) STORED,
    revision_ver integer
);


--
-- Name: COLUMN pc_result.battery_id; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.pc_result.battery_id IS 'item.serial of the battery that was checked.';


--
-- Name: COLUMN pc_result.produced_on; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.pc_result.produced_on IS 'Local production date; see bs_result.produced_on.';


--
-- Name: COLUMN pc_result.revision_ver; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.pc_result.revision_ver IS 'The number of the revision this run was made under (public.revision.ver, for this table''s station - the ledger is keyed by (station, ver), so join with the station spelled out). NULL means the row was written before revision tracking existed (2026-10-20) - not an unknown revision: the stations refuse to start a test until their config.ini names one. Deliberately not a foreign key: BS and HP queue results while the database is unreachable, and an unregistered version must not make a measured result impossible to store.';


--
-- Name: pc_result_id_seq1; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.pc_result ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.pc_result_id_seq1
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: revision; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.revision (
    station character varying(8) NOT NULL,
    ver integer NOT NULL,
    released_at timestamp with time zone NOT NULL,
    git_ref character varying(64),
    settings_sha256 character(64),
    changes text,
    app_version character varying(20),
    CONSTRAINT ck_revision_station CHECK (((station)::text = ANY (ARRAY[('bs'::character varying)::text, ('pc'::character varying)::text, ('wd'::character varying)::text, ('bc'::character varying)::text, ('ft'::character varying)::text, ('hp'::character varying)::text]))),
    CONSTRAINT ck_revision_ver CHECK ((ver >= 1))
);


--
-- Name: TABLE revision; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.revision IS 'One row per released revision of a station. A revision bundles the station''s software
     (git_ref) with the test settings it runs; `changes` says what moved since the previous
     one. The record of what was released - not the source of run-time parameters, which
     stay in the station''s config.ini.';


--
-- Name: COLUMN revision.station; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.revision.station IS 'Which station this revision belongs to: bs / pc / wd / bc / ft / hp. Revisions are
     numbered per station, so this is part of the key - ver alone means nothing.';


--
-- Name: COLUMN revision.ver; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.revision.ver IS 'The number every result row of that station carries in revision_ver: 1, 2, 3 ... counted
     per station, never reused. A result row has no station column, so joining it to this
     table needs the station spelled out: r.station = ''bs'' AND r.ver = b.revision_ver.';


--
-- Name: COLUMN revision.released_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.revision.released_at IS 'When the revision was released into production - not when this row was entered.';


--
-- Name: COLUMN revision.git_ref; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.revision.git_ref IS 'The commit or tag the station was built from (e.g. a1b2c3d or hp-3). The only link from
     a revision back to the code that produced it - keep it filled.';


--
-- Name: COLUMN revision.settings_sha256; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.revision.settings_sha256 IS 'Fingerprint of the settings this release carries: shared/release.py hashes the station''s
     machine-independent config sections and the data files it ships (battery_spec.json, WD''s
     layouts). Each station recomputes it at start-up and reports a mismatch, which is how an
     edit that never became a release gets noticed.';


--
-- Name: COLUMN revision.changes; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.revision.changes IS 'What changed since the previous revision of this station, in one line or two. The
     parameters themselves are in the build; this says what moved and why.';


--
-- Name: COLUMN revision.app_version; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.revision.app_version IS 'The app''s own version at this release, as apps/<App>/version.txt records it (1.0.0).
     It sits next to git_ref: git_ref names the commit, this names the build the station
     showed and the changelog describes. NULL on the 2026-10-20 seed rows, which predate
     version.txt. Deliberately not part of the key - a version number is only unique
     within one app, while revisions are counted per station as (station, ver).';


--
-- Name: serial_rule; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.serial_rule (
    kind character varying(16) NOT NULL,
    prefix_length integer NOT NULL,
    length integer NOT NULL,
    CONSTRAINT ck_serial_rule_kind CHECK (((kind)::text = ANY ((ARRAY['part'::character varying, 'battery'::character varying, 'product'::character varying])::text[]))),
    CONSTRAINT serial_rule_length_check CHECK (((length = 0) OR ((length >= prefix_length) AND (length <= 64)))),
    CONSTRAINT serial_rule_prefix_length_check CHECK (((prefix_length >= 1) AND (prefix_length <= 16)))
);


--
-- Name: TABLE serial_rule; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.serial_rule IS 'How a serial is shaped: the leading prefix_length digits are the model id, and the whole thing is `length` digits. The stations read this instead of each keeping its own copy of the rule.';


--
-- Name: COLUMN serial_rule.prefix_length; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.serial_rule.prefix_length IS 'Leading digits that name a model - the model id, so all three kinds use 6.';


--
-- Name: COLUMN serial_rule.length; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.serial_rule.length IS 'How many digits a serial of this kind has. 0 means "use the default" - part 16, battery 14, product 20, as shared/serials.py resolves it; any other value is used as it stands.';


--
-- Name: wd_detail; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.wd_detail (
    wd_result_id bigint CONSTRAINT wd_detail_wd_result_id_not_null1 NOT NULL,
    wd_num character varying(255) CONSTRAINT wd_detail_wd_num_not_null1 NOT NULL,
    welding_location character varying(255) NOT NULL,
    x_coordinate numeric(10,4) NOT NULL,
    y_coordinate numeric(10,4) NOT NULL,
    z_coordinate numeric(10,4) NOT NULL,
    r_coordinate numeric(10,4) NOT NULL,
    welding_time timestamp with time zone NOT NULL,
    data_type character varying(255),
    standard_number character varying(255),
    power_code character varying(255),
    peak_current_ka numeric(10,4),
    average_current_ka numeric(10,4),
    peak_voltage_v numeric(10,4),
    average_voltage_v numeric(10,4),
    power_kw numeric(10,4),
    resistance_mo numeric(10,4),
    pressure_1_n numeric(10,4),
    pressure_2_n numeric(10,4),
    result character varying(255),
    welding_on date GENERATED ALWAYS AS (((welding_time AT TIME ZONE 'Asia/Kuala_Lumpur'::text))::date) STORED,
    CONSTRAINT ck_wd_detail_result CHECK (((result)::text = ANY ((ARRAY['OK'::character varying, 'NG'::character varying])::text[])))
);


--
-- Name: COLUMN wd_detail.welding_on; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.wd_detail.welding_on IS 'Local date of the weld; see bs_result.produced_on.';


--
-- Name: wd_result; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.wd_result (
    id bigint CONSTRAINT wd_result_id_not_null1 NOT NULL,
    employee_id character varying(255),
    battery_id character varying(255) NOT NULL,
    produced_time timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    pass boolean DEFAULT false CONSTRAINT wd_result_pass_not_null1 NOT NULL,
    produced_on date GENERATED ALWAYS AS (((produced_time AT TIME ZONE 'Asia/Kuala_Lumpur'::text))::date) STORED,
    revision_ver integer
);


--
-- Name: COLUMN wd_result.battery_id; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.wd_result.battery_id IS 'item.serial of the battery that was welded.';


--
-- Name: COLUMN wd_result.produced_on; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.wd_result.produced_on IS 'Local production date; see bs_result.produced_on.';


--
-- Name: COLUMN wd_result.revision_ver; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.wd_result.revision_ver IS 'The number of the revision this run was made under (public.revision.ver, for this table''s station - the ledger is keyed by (station, ver), so join with the station spelled out). NULL means the row was written before revision tracking existed (2026-10-20) - not an unknown revision: the stations refuse to start a test until their config.ini names one. Deliberately not a foreign key: BS and HP queue results while the database is unreachable, and an unregistered version must not make a measured result impossible to store.';


--
-- Name: wd_result_id_seq1; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.wd_result ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.wd_result_id_seq1
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: work_order; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.work_order (
    id character varying(255) CONSTRAINT work_order_id_not_null1 NOT NULL,
    product_model_id character varying(255),
    status character varying(255),
    created_time timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT work_order_status_check1 CHECK (((status)::text = ANY ((ARRAY['PENDING'::character varying, 'PROCESSING'::character varying, 'COMPLETED'::character varying, 'CANCELLED'::character varying])::text[])))
);


--
-- Name: battery_spec battery_spec_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.battery_spec
    ADD CONSTRAINT battery_spec_pkey PRIMARY KEY (model_id);


--
-- Name: bom_line bom_line_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bom_line
    ADD CONSTRAINT bom_line_pkey PRIMARY KEY (parent_model_id, component_model_id);


--
-- Name: bs_result bs_result_battery_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bs_result
    ADD CONSTRAINT bs_result_battery_id_key UNIQUE (battery_id);


--
-- Name: bs_result bs_result_pkey1; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bs_result
    ADD CONSTRAINT bs_result_pkey1 PRIMARY KEY (id);


--
-- Name: composition composition_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.composition
    ADD CONSTRAINT composition_pkey PRIMARY KEY (id);


--
-- Name: employee employee_pkey1; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.employee
    ADD CONSTRAINT employee_pkey1 PRIMARY KEY (id);


--
-- Name: ft_detail ft_detail_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ft_detail
    ADD CONSTRAINT ft_detail_pkey PRIMARY KEY (ft_result_id, step);


--
-- Name: ft_result ft_result_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ft_result
    ADD CONSTRAINT ft_result_pkey PRIMARY KEY (id);


--
-- Name: hp_detail hp_detail_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.hp_detail
    ADD CONSTRAINT hp_detail_pkey PRIMARY KEY (hp_result_id, step);


--
-- Name: hp_result hp_result_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.hp_result
    ADD CONSTRAINT hp_result_pkey PRIMARY KEY (id);


--
-- Name: item item_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.item
    ADD CONSTRAINT item_pkey PRIMARY KEY (id);


--
-- Name: item item_serial_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.item
    ADD CONSTRAINT item_serial_key UNIQUE (serial);


--
-- Name: model model_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.model
    ADD CONSTRAINT model_pkey PRIMARY KEY (id);


--
-- Name: ops_backup_health ops_backup_health_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ops_backup_health
    ADD CONSTRAINT ops_backup_health_pkey PRIMARY KEY (ts);


--
-- Name: ops_host_state ops_host_state_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ops_host_state
    ADD CONSTRAINT ops_host_state_pkey PRIMARY KEY (ip);


--
-- Name: ops_metrics ops_metrics_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ops_metrics
    ADD CONSTRAINT ops_metrics_pkey PRIMARY KEY (ts);


--
-- Name: ops_os_metrics ops_os_metrics_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ops_os_metrics
    ADD CONSTRAINT ops_os_metrics_pkey PRIMARY KEY (ts);


--
-- Name: ops_query_calls ops_query_calls_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ops_query_calls
    ADD CONSTRAINT ops_query_calls_pkey PRIMARY KEY (ts, station_id);


--
-- Name: ops_station_state ops_station_state_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ops_station_state
    ADD CONSTRAINT ops_station_state_pkey PRIMARY KEY (station_id, ip);


--
-- Name: pc_image pc_image_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pc_image
    ADD CONSTRAINT pc_image_pkey PRIMARY KEY (pc_result_id);


--
-- Name: pc_result pc_result_battery_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pc_result
    ADD CONSTRAINT pc_result_battery_id_key UNIQUE (battery_id);


--
-- Name: pc_result pc_result_pkey1; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pc_result
    ADD CONSTRAINT pc_result_pkey1 PRIMARY KEY (id);


--
-- Name: revision revision_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.revision
    ADD CONSTRAINT revision_pkey PRIMARY KEY (station, ver);


--
-- Name: serial_rule serial_rule_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.serial_rule
    ADD CONSTRAINT serial_rule_pkey PRIMARY KEY (kind);


--
-- Name: ft_result uq_ft_result_item_time; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ft_result
    ADD CONSTRAINT uq_ft_result_item_time UNIQUE (item_id, produced_time);


--
-- Name: hp_result uq_hp_result_serial_time; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.hp_result
    ADD CONSTRAINT uq_hp_result_serial_time UNIQUE (product_serial, produced_time);


--
-- Name: model uq_model_id_kind; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.model
    ADD CONSTRAINT uq_model_id_kind UNIQUE (id, kind);


--
-- Name: wd_detail wd_detail_pkey1; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wd_detail
    ADD CONSTRAINT wd_detail_pkey1 PRIMARY KEY (wd_result_id, wd_num);


--
-- Name: wd_result wd_result_battery_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wd_result
    ADD CONSTRAINT wd_result_battery_id_key UNIQUE (battery_id);


--
-- Name: wd_result wd_result_pkey1; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wd_result
    ADD CONSTRAINT wd_result_pkey1 PRIMARY KEY (id);


--
-- Name: work_order work_order_pkey1; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.work_order
    ADD CONSTRAINT work_order_pkey1 PRIMARY KEY (id);


--
-- Name: idx_bs_result_employee; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_bs_result_employee ON public.bs_result USING btree (employee_id);


--
-- Name: idx_bs_result_produced_on; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_bs_result_produced_on ON public.bs_result USING btree (produced_on);


--
-- Name: idx_bs_result_produced_time; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_bs_result_produced_time ON public.bs_result USING btree (produced_time);


--
-- Name: idx_composition_component; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_composition_component ON public.composition USING btree (component_item_id);


--
-- Name: idx_composition_parent; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_composition_parent ON public.composition USING btree (parent_item_id);


--
-- Name: idx_ft_result_employee; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_ft_result_employee ON public.ft_result USING btree (employee_id);


--
-- Name: idx_ft_result_item; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_ft_result_item ON public.ft_result USING btree (item_id);


--
-- Name: idx_ft_result_produced_on; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_ft_result_produced_on ON public.ft_result USING btree (produced_on);


--
-- Name: idx_ft_result_produced_time; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_ft_result_produced_time ON public.ft_result USING btree (produced_time);


--
-- Name: idx_hp_result_employee; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_hp_result_employee ON public.hp_result USING btree (employee_id);


--
-- Name: idx_hp_result_produced_on; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_hp_result_produced_on ON public.hp_result USING btree (produced_on);


--
-- Name: idx_hp_result_produced_time; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_hp_result_produced_time ON public.hp_result USING btree (produced_time);


--
-- Name: idx_item_model; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_item_model ON public.item USING btree (model_id);


--
-- Name: idx_item_registered_on; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_item_registered_on ON public.item USING btree (registered_on);


--
-- Name: idx_item_wo; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_item_wo ON public.item USING btree (work_order_id);


--
-- Name: idx_ops_query_calls_station_ts; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_ops_query_calls_station_ts ON public.ops_query_calls USING btree (station_id, ts DESC);


--
-- Name: idx_pc_result_employee; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_pc_result_employee ON public.pc_result USING btree (employee_id);


--
-- Name: idx_pc_result_produced_on; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_pc_result_produced_on ON public.pc_result USING btree (produced_on);


--
-- Name: idx_pc_result_produced_time; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_pc_result_produced_time ON public.pc_result USING btree (produced_time);


--
-- Name: idx_wd_detail_welding_on; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_wd_detail_welding_on ON public.wd_detail USING btree (welding_on);


--
-- Name: idx_wd_detail_welding_time; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_wd_detail_welding_time ON public.wd_detail USING btree (welding_time);


--
-- Name: idx_wd_result_employee; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_wd_result_employee ON public.wd_result USING btree (employee_id);


--
-- Name: idx_wd_result_produced_on; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_wd_result_produced_on ON public.wd_result USING btree (produced_on);


--
-- Name: idx_wd_result_produced_time; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_wd_result_produced_time ON public.wd_result USING btree (produced_time);


--
-- Name: idx_work_order_product; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_work_order_product ON public.work_order USING btree (product_model_id);


--
-- Name: uq_composition_live; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_composition_live ON public.composition USING btree (component_item_id) WHERE (removed_at IS NULL);


--
-- Name: bom_line bom_line_component_model_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bom_line
    ADD CONSTRAINT bom_line_component_model_id_fkey FOREIGN KEY (component_model_id) REFERENCES public.model(id);


--
-- Name: bom_line bom_line_parent_model_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bom_line
    ADD CONSTRAINT bom_line_parent_model_id_fkey FOREIGN KEY (parent_model_id) REFERENCES public.model(id) ON DELETE CASCADE;


--
-- Name: composition composition_component_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.composition
    ADD CONSTRAINT composition_component_item_id_fkey FOREIGN KEY (component_item_id) REFERENCES public.item(id);


--
-- Name: composition composition_installed_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.composition
    ADD CONSTRAINT composition_installed_by_fkey FOREIGN KEY (installed_by) REFERENCES public.employee(id) ON DELETE SET NULL;


--
-- Name: composition composition_parent_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.composition
    ADD CONSTRAINT composition_parent_item_id_fkey FOREIGN KEY (parent_item_id) REFERENCES public.item(id) ON DELETE CASCADE;


--
-- Name: composition composition_removed_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.composition
    ADD CONSTRAINT composition_removed_by_fkey FOREIGN KEY (removed_by) REFERENCES public.employee(id) ON DELETE SET NULL;


--
-- Name: battery_spec fk_battery_spec_model; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.battery_spec
    ADD CONSTRAINT fk_battery_spec_model FOREIGN KEY (model_id, kind) REFERENCES public.model(id, kind) ON DELETE CASCADE;


--
-- Name: bs_result fk_bs_result_employee; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bs_result
    ADD CONSTRAINT fk_bs_result_employee FOREIGN KEY (employee_id) REFERENCES public.employee(id) ON DELETE SET NULL;


--
-- Name: bs_result fk_bs_result_item; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bs_result
    ADD CONSTRAINT fk_bs_result_item FOREIGN KEY (battery_id) REFERENCES public.item(serial);


--
-- Name: ft_detail fk_ft_detail_ft_result; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ft_detail
    ADD CONSTRAINT fk_ft_detail_ft_result FOREIGN KEY (ft_result_id) REFERENCES public.ft_result(id) ON UPDATE CASCADE ON DELETE CASCADE;


--
-- Name: ft_result fk_ft_result_employee; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ft_result
    ADD CONSTRAINT fk_ft_result_employee FOREIGN KEY (employee_id) REFERENCES public.employee(id) ON DELETE SET NULL;


--
-- Name: ft_result fk_ft_result_item; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ft_result
    ADD CONSTRAINT fk_ft_result_item FOREIGN KEY (item_id) REFERENCES public.item(id);


--
-- Name: hp_detail fk_hp_detail_hp_result; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.hp_detail
    ADD CONSTRAINT fk_hp_detail_hp_result FOREIGN KEY (hp_result_id) REFERENCES public.hp_result(id) ON UPDATE CASCADE ON DELETE CASCADE;


--
-- Name: hp_result fk_hp_result_employee; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.hp_result
    ADD CONSTRAINT fk_hp_result_employee FOREIGN KEY (employee_id) REFERENCES public.employee(id) ON DELETE SET NULL;


--
-- Name: hp_result fk_hp_result_item; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.hp_result
    ADD CONSTRAINT fk_hp_result_item FOREIGN KEY (product_serial) REFERENCES public.item(serial);


--
-- Name: pc_image fk_pc_image_pc_result; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pc_image
    ADD CONSTRAINT fk_pc_image_pc_result FOREIGN KEY (pc_result_id) REFERENCES public.pc_result(id) ON UPDATE CASCADE ON DELETE CASCADE;


--
-- Name: pc_result fk_pc_result_employee; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pc_result
    ADD CONSTRAINT fk_pc_result_employee FOREIGN KEY (employee_id) REFERENCES public.employee(id) ON DELETE SET NULL;


--
-- Name: pc_result fk_pc_result_item; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pc_result
    ADD CONSTRAINT fk_pc_result_item FOREIGN KEY (battery_id) REFERENCES public.item(serial);


--
-- Name: wd_detail fk_wd_detail_wd_result; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wd_detail
    ADD CONSTRAINT fk_wd_detail_wd_result FOREIGN KEY (wd_result_id) REFERENCES public.wd_result(id) ON UPDATE CASCADE ON DELETE CASCADE;


--
-- Name: wd_result fk_wd_result_employee; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wd_result
    ADD CONSTRAINT fk_wd_result_employee FOREIGN KEY (employee_id) REFERENCES public.employee(id) ON DELETE SET NULL;


--
-- Name: wd_result fk_wd_result_item; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wd_result
    ADD CONSTRAINT fk_wd_result_item FOREIGN KEY (battery_id) REFERENCES public.item(serial);


--
-- Name: work_order fk_work_order_product_model; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.work_order
    ADD CONSTRAINT fk_work_order_product_model FOREIGN KEY (product_model_id) REFERENCES public.model(id);


--
-- Name: item item_model_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.item
    ADD CONSTRAINT item_model_id_fkey FOREIGN KEY (model_id) REFERENCES public.model(id);


--
-- Name: item item_registered_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.item
    ADD CONSTRAINT item_registered_by_fkey FOREIGN KEY (registered_by) REFERENCES public.employee(id) ON DELETE SET NULL;


--
-- Name: item item_work_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.item
    ADD CONSTRAINT item_work_order_id_fkey FOREIGN KEY (work_order_id) REFERENCES public.work_order(id);


--
-- PostgreSQL database dump complete
--


