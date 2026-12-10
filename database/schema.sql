-- Schema of the toy moldb, taken verbatim from the original public schema (the original runs
-- pg18/rdkit4.8; the toy uses the pinned RDKit cartridge image).
-- Columns and types are identical to the original. mol (type mol) and mfp2 (type bfp) are
-- recomputed from smiles after loading (build.sh).
CREATE EXTENSION IF NOT EXISTS rdkit;

-- Re-runnable: drop the existing toy tables first, so running build.sh twice is safe.
DROP TABLE IF EXISTS public.property_statistics CASCADE;
DROP TABLE IF EXISTS public.molecule_properties_dense CASCADE;
DROP TABLE IF EXISTS public.properties CASCADE;
DROP TABLE IF EXISTS public.molecules CASCADE;

CREATE TABLE public.molecules (
    "id" integer NOT NULL,
    "smiles" text NOT NULL,
    "inchikey" character varying(27) NOT NULL,
    "source_id" integer,
    "created_at" timestamp without time zone,
    "updated_at" timestamp without time zone,
    "mol" mol,
    "mfp2" bfp,
    "cid" integer,
    "cas_id" character varying(20),
    PRIMARY KEY ("id")
);

CREATE TABLE public.molecule_properties_dense (
    "molecule_id" integer NOT NULL,
    "mw" double precision,
    "aa" integer,
    "psa" real,
    "rb" integer,
    "hbd" integer,
    "hba" integer,
    "f" integer,
    "s" integer,
    "as" real,
    "aw" real,
    "bp" real,
    "ccs" real,
    "cmc" real,
    "cpg" real,
    "cpl" real,
    "cps" real,
    "ct" real,
    "dk" real,
    "dm" real,
    "ds" real,
    "hc" real,
    "hf" real,
    "hm" real,
    "hv" real,
    "ip" real,
    "ld" real,
    "lf" real,
    "lm" real,
    "lp" real,
    "mec" real,
    "mp" real,
    "mvl" real,
    "mvs" real,
    "pka" real,
    "pol" real,
    "sle" real,
    "vp" real,
    "ws" real,
    "as_std" real,
    "aw_std" real,
    "bp_std" real,
    "ccs_std" real,
    "cmc_std" real,
    "cpg_std" real,
    "cpl_std" real,
    "cps_std" real,
    "ct_std" real,
    "dk_std" real,
    "dm_std" real,
    "ds_std" real,
    "hc_std" real,
    "hf_std" real,
    "hm_std" real,
    "hv_std" real,
    "ip_std" real,
    "ld_std" real,
    "lf_std" real,
    "lm_std" real,
    "lp_std" real,
    "mec_std" real,
    "mp_std" real,
    "mvl_std" real,
    "mvs_std" real,
    "pka_std" real,
    "pol_std" real,
    "sle_std" real,
    "vp_std" real,
    "ws_std" real,
    "created_at" timestamp without time zone,
    PRIMARY KEY ("molecule_id")
);

CREATE TABLE public.property_statistics (
    "property_id" integer NOT NULL,
    "code" character varying(50),
    "name" text,
    "unit" text,
    "category" character varying(50),
    "column_name" character varying(50),
    "min_value" double precision,
    "max_value" double precision,
    "avg_value" double precision,
    "median_value" double precision,
    "count" bigint,
    "histogram" json,
    PRIMARY KEY ("property_id")
);

CREATE TABLE public.properties (
    "id" integer NOT NULL,
    "code" character varying(50) NOT NULL,
    "column_name" character varying(50) NOT NULL,
    "name" text NOT NULL,
    "unit" text,
    "description" text,
    "category" character varying(50) NOT NULL,
    "is_filterable" boolean NOT NULL,
    "created_at" timestamp without time zone,
    PRIMARY KEY ("id")
);
