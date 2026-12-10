-- Indexes for the toy moldb. Run AFTER the data is loaded and mol/mfp2 recomputed.
-- Mirrors the indexes of the original public schema, so substructure (@>), similarity
-- (%%/tanimoto) and identifier lookups have the same access paths as the original.

-- structure search (substructure): GiST on mol
CREATE INDEX IF NOT EXISTS idx_molecules_mol_gist  ON public.molecules USING gist (mol)  WHERE (mol  IS NOT NULL);
-- similarity search: GiST on the Morgan fingerprint
CREATE INDEX IF NOT EXISTS idx_molecules_mfp2_gist ON public.molecules USING gist (mfp2) WHERE (mfp2 IS NOT NULL);
-- identifier lookups
CREATE UNIQUE INDEX IF NOT EXISTS molecules_inchikey_key ON public.molecules USING btree (inchikey);
CREATE INDEX IF NOT EXISTS idx_molecules_cid     ON public.molecules USING hash  (cid);
CREATE INDEX IF NOT EXISTS idx_molecules_cas_id  ON public.molecules USING btree (cas_id text_pattern_ops);
CREATE INDEX IF NOT EXISTS idx_molecules_smiles  ON public.molecules USING hash  (smiles);

ANALYZE public.molecules;
ANALYZE public.molecule_properties_dense;
