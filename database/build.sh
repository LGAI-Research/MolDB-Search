#!/usr/bin/env bash
# Build the one-row stub shipped with this release, from the committed dump.
#
#   ./build.sh [stub]
#
# Re-running is safe: the schema drops its tables first.
#
# To use your own data instead, load it into the same schema (schema.sql). Connection
# settings are in toy_config_<name>.json next to this script; point the agent at one with
# MOLDB_CONFIG, for example:
#
#   MOLDB_CONFIG=$(pwd)/toy_config_stub.json python -m ...
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

NAME="${1:-stub}"
case "$NAME" in
  stub) SERVICE=toydb_stub; PORT=55433 ;;
  *) echo "[build] unknown database: $NAME (this package ships only 'stub')" >&2; exit 2 ;;
esac
DATA="data/$NAME"

for f in molecules molecule_properties_dense properties; do
  [[ -f "$DATA/$f.csv.gz" ]] || { echo "[build] ERROR: $DATA/$f.csv.gz is missing" >&2; exit 1; }
done

# psql runs inside the container, so Docker is the only thing this needs on the host. The
# dumps live on the host, so they are piped in over stdin instead of read by the server.
PSQL=(docker compose exec -T -e PGPASSWORD=benchmark "$SERVICE"
      psql -U benchmark -d moldb -v ON_ERROR_STOP=1 -q)

echo "[build] database=$NAME service=$SERVICE port=$PORT"

echo "[build] 1/6 starting the container ..."
docker compose up -d "$SERVICE"

echo "[build] 2/6 waiting for the database ..."
for i in $(seq 1 40); do
  docker compose exec -T "$SERVICE" pg_isready -U benchmark -d moldb >/dev/null 2>&1 && break
  sleep 2
  [[ $i -eq 40 ]] && { echo "[build] ERROR: the database did not become ready in time" >&2; exit 1; }
done

echo "[build] 3/6 creating the schema ..."
"${PSQL[@]}" < schema.sql

echo "[build] 4/6 loading the data ..."
gzip -dc "$DATA/molecules.csv.gz" | "${PSQL[@]}" -c "\copy public.molecules(id,smiles,inchikey,source_id,cid,cas_id) FROM STDIN WITH (FORMAT csv, HEADER true, NULL '\N')"
gzip -dc "$DATA/molecule_properties_dense.csv.gz" | "${PSQL[@]}" -c "\copy public.molecule_properties_dense FROM STDIN WITH (FORMAT csv, HEADER true, NULL '\N')"
gzip -dc "$DATA/properties.csv.gz" | "${PSQL[@]}" -c "\copy public.properties FROM STDIN WITH (FORMAT csv, HEADER true, NULL '\N')"

# A SMILES that does not parse is skipped rather than failing the build; its mol and mfp2
# stay empty.
echo "[build] 5/6 recomputing mol/mfp2 from the SMILES, then the indexes ..."
"${PSQL[@]}" -c "UPDATE public.molecules SET mol = mol_from_smiles(smiles::cstring) WHERE is_valid_smiles(smiles::cstring);"
"${PSQL[@]}" -c "UPDATE public.molecules SET mfp2 = morganbv_fp(mol) WHERE mol IS NOT NULL;"
"${PSQL[@]}" < indexes.sql

echo "[build] 6/6 recomputing property_statistics over the loaded rows ..."
"${PSQL[@]}" <<'SQL'
DO $$
DECLARE r record; c text;
BEGIN
  DELETE FROM public.property_statistics;
  FOR r IN SELECT id, code, name, unit, category, column_name FROM public.properties LOOP
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_name='molecule_properties_dense' AND column_name=r.column_name) THEN
      c := quote_ident(r.column_name);
      EXECUTE format(
        'INSERT INTO public.property_statistics(property_id,code,name,unit,category,column_name,min_value,max_value,avg_value,median_value,count)
         SELECT %L,%L,%L,%L,%L,%L, min(%s)::float8, max(%s)::float8, avg(%s)::float8,
                percentile_cont(0.5) WITHIN GROUP (ORDER BY (%s)::float8), count(%s)
         FROM public.molecule_properties_dense',
        r.id, r.code, r.name, r.unit, r.category, r.column_name, c, c, c, c, c);
    END IF;
  END LOOP;
END $$;
SQL

echo "[build] done. Connect with toy_config_${NAME}.json (MOLDB_CONFIG)."
