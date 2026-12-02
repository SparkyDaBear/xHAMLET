# xHAMLET Result Catalog Schema

The tables, views and import rules of the result catalog, as implemented by
[`scripts/sync_result_database.py`](../scripts/sync_result_database.py),
[`scripts/ppi_index.py`](../scripts/ppi_index.py) and
[`scripts/sync_reference_ppis.py`](../scripts/sync_reference_ppis.py). The database is SQLite by
default (`xhamlet-results.sqlite3`, ignored by git); PostgreSQL 16+ is supported with
`--database-url` or `XHAMLET_DATABASE_URL`. In PostgreSQL the JSON columns are `JSONB` and flags are
`BOOLEAN`; in SQLite JSON is stored as `TEXT` and flags as `INTEGER` 0/1.

Verified on 2026-12-01 against the table definitions in the importer and a copy of the live
SQLite catalog. A larger normalized mzIdentML design that was never built is kept, clearly marked,
in [analysis/MZIDENTML_NORMALIZED_SCHEMA_PROPOSAL.md](analysis/MZIDENTML_NORMALIZED_SCHEMA_PROPOSAL.md).
How the catalog feeds the website: [RESULT_CATALOG_AND_EXPLORER.md](RESULT_CATALOG_AND_EXPLORER.md).

---

## 1. What is and is not stored

Stored: project metadata, the complete LLM output and each parsed response, a record of every file
under `store/<PXD>/` (with SHA-256 and, for small text and JSON files, the content), the ReLink
search runs and mzIdentML document summaries, the FDR-passing non-decoy crosslink matches, promoted
AF3 predictions, reference co-complex data, and the derived protein-pair (PPI) index.

Not stored: RAW, mzML and FASTA files (suffixes `.raw`, `.mzml`, `.fasta`, `.fas`, `.fa` are
skipped), and individual PSMs, peptides, protein evidence or CV/user parameters from the
mzIdentML; those stay in `results.mzid` on disk. Every other file under `store/<PXD>/` is recorded
and hashed, including large ReLink outputs, which is what makes syncing large PXDs slow.

---

## 2. Table map

```
project ──< pipeline_run ──┬─< llm_output ──< llm_response
 (1 per PXD) (1 per project) ├─< output_artifact
                            ├─< source_file
                            ├─< af3_prediction
                            └─< search_run ──< mzid_document ──< crosslink_match ──< crosslink_match_ppi
                                                                                          │
reference_source ──< reference_complex ──< reference_complex_member                       ▼
        └──────────< reference_ppi                                          ppi (derived hub, one row per pair)

xp_calculation ──< xp_model_result ──< xp_observation   (NCEMS XP scoring; separate importer)
catalog_schema_version                                  (schema version, currently 1)
```

`──<` means one-to-many; every child cascades on delete from its parent.

---

## 3. Project and provenance

### `project`
One row per PXD.

| Column | Meaning |
|---|---|
| `project_id` | Primary key |
| `accession` | PXD accession, unique |
| `title` | PRIDE project title |
| `xhamlet_commit` | Git commit of the repository when the PXD was last synced |
| `created_at`, `updated_at` | Row timestamps |

### `pipeline_run`
The imported state of one PXD directory. The importer **replaces** a project's run on every
import (it deletes the old `pipeline_run`, which cascades to everything below it, then inserts the
new one), so each project has exactly one run.

| Column | Meaning |
|---|---|
| `pipeline_run_id`, `project_id` | Keys |
| `source_signature` | SHA-256 over each catalogued file's relative path, size and mtime. An import is skipped when a run with the same signature exists |
| `source_root` | Absolute path of the `store/<PXD>` directory |
| `processed_at` | From `enhanced/metadata.json` (`processed_at`, else its save time) |
| `imported_at` | Import time |
| `accepted` | True when `enhanced/metadata.json` has `stages.compilation == "success"`; false means the PXD was catalogued but is incomplete |
| `stage_status` | The `stages` map from `enhanced/metadata.json` |
| `enhanced_metadata` | The whole `enhanced/metadata.json` |

---

## 4. LLM results

### `llm_output`
One row per run, if `llm/responses.json` exists and is non-empty: `saved_at`, the full file in
`source_json`, and its `source_sha256`.

### `llm_response`
One row per field in `responses.json` (for example `comment[cross-linker]`), unique on
`(llm_output_id, field_key)`.

| Column | Source in the response object |
|---|---|
| `field_key` | The key, such as `comment[cross-linker]` |
| `prompt_group`, `model` | `prompt_group`, `model` |
| `raw_response_text` | `response` |
| `parsed_json` | `parsed` |
| `value_json`, `accession_json` | `parsed.value`, `parsed.accession` |
| `confidence`, `evidence_quote`, `evidence_location` | The same-named `parsed` fields |

---

## 5. Files

### `output_artifact`
One row per catalogued file under `store/<PXD>/`, unique on `(pipeline_run_id, relative_path)`.

| Column | Meaning |
|---|---|
| `artifact_type` | The first path component if it is one of `pride`, `pmc`, `llm`, `enhanced`, `assessment`, `sdrf`, `configs`, `relink`, `af3_predictions`; otherwise `other` (for example `search_results/`) |
| `byte_size`, `modified_at`, `sha256` | File facts |
| `content_json` | Parsed content of `.json` files (the `data` object when the file has the standard `metadata`/`data` wrapper) |
| `content_text` | Text of `.conf`, `.csv`, `.sdrf` and `.tsv` files |

Files larger than the inline limit (16 MiB by default for SQLite; override with
`--max-inline-artifact-bytes`) get `content_json = {"content_omitted": ...}` and no text.

### `source_file`
The RAW file names known for the PXD (`filename`), unique per run. `assignment_json` is always
`{}`: per-file LLM assignments were retired with file clustering.

---

## 6. Searches and crosslinks

### `search_run`
One row per ReLink run directory containing at least one `.mzid` (the directory above `results/`).

| Column | Meaning |
|---|---|
| `run_path` | Path relative to `store/<PXD>/`, for example `relink/taxid_9606/dsso` |
| `taxid` | From the enclosing `taxid_<id>` directory name |
| `crosslinker_config` | JSON list of the `crosslinker:` lines found in the run's `*crosslink*.conf` files |
| `fasta_path` | FASTA path read from the ReLink HTML report, if found |
| `status` | `complete` for every run found (runs without an mzIdentML are not recorded) |
| `metadata_json` | `{"mzid_count": n}` |

### `mzid_document`
One row per mzIdentML file in a run: relative path, SHA-256, header fields (`xml_id`, `version`,
`namespace_uri`, `creation_time`, `document_metadata`), the counts `spectrum_result_count`,
`spectrum_item_count` and `passing_item_count`, and `is_complete` (the file was parsed to its end).

### `crosslink_match`
One row per spectrum and crosslink group, unique on
`(mzid_document_id, spectrum_native_id, crosslink_group_key)`.

A match is stored only if all of these hold: the spectrum identification item has
`passThreshold="true"` and `rank="1"`; both an alpha and a beta peptide side exist; and neither side
has peptide evidence flagged as a decoy (xiFDR keeps target-decoy and decoy-decoy matches for FDR
estimation, and they are excluded here). Because only passing rows are kept, `pass_threshold` is
always true.

| Column | Meaning |
|---|---|
| `source_file` | RAW file name resolved from the mzML location, or `NULL` if it did not match exactly one RAW name |
| `spectrum_native_id`, `scan_number` | Spectrum identifier and its scan number |
| `alpha_sequence`, `beta_sequence` | Peptide sequences |
| `alpha_proteins`, `beta_proteins` | JSON lists of non-decoy protein accessions |
| `alpha_positions`, `beta_positions` | JSON lists of `ACCESSION:start-end` |
| `alpha_link_sites`, `beta_link_sites` | JSON lists of link-site locations within the peptides |
| `charge_state`, `xi_score` | From the alpha item |

---

## 7. AF3 predictions

### `af3_prediction`
One row per promoted AlphaFold3 model found under `store/<PXD>/af3_predictions/<job>/`, unique on
`(pipeline_run_id, job_name)`: `protein_a`, `protein_b`, `supporting_crosslinks`, `max_xi_score`,
`ambiguous`, the AF3 confidences `ptm`, `iptm`, `ranking_score`, `has_clash`,
`fraction_disordered`, the structure file path (`structure_relative_path`) and the full
`summary_confidences`. See `scripts/promote_af3_predictions.py` for how models arrive.

---

## 8. Reference PPIs and the PPI index

`scripts/sync_reference_ppis.py` downloads hu.MAP 3.0 (the complexes file, all confidence tiers) and
Complex Portal (human, curated entries only) into `reference_data/` and loads them. These are
co-complex memberships, not direct contacts, and the two sources are not independent
(hu.MAP 3.0 was trained and tested on Complex Portal). The hu.MAP scored interaction network is
**not** loaded.

| Table | Key | Meaning |
|---|---|---|
| `reference_source` | `(name, release)` | Source, release, URL, SHA-256, license, citation, fetch time, `complex_count`, `pair_count` |
| `reference_complex` | `(reference_source_id, complex_id)` | One complex: `name`, `taxid`, hu.MAP `confidence_tier` or Complex Portal `evidence_code`, `member_count`, `dropped_participants` |
| `reference_complex_member` | `(reference_complex_id, accession)` | Base UniProt accession and `stoichiometry` (NULL if unknown) |
| `reference_ppi` | `(reference_source_id, accession_a, accession_b)` | Unordered co-complex pair (`accession_a` sorts first): `complex_count`, `complex_ids` (JSON), `best_tier`, `evidence_codes`. Self pairs are not stored |
| `crosslink_match_ppi` | `(crosslink_match_id, accession_a, accession_b)` | Derived. Each crosslink match expanded to its candidate protein pairs (isoform and chain suffixes stripped), with peptides and positions oriented to A/B and an `is_ambiguous` flag |
| `ppi` | `(accession_a, accession_b)` | Derived hub: every pair seen in ReLink or in a reference source, with `relink_match_count`, `relink_unambiguous_match_count`, `relink_project_count`, `relink_best_xi_score`, `complex_portal_complex_count`, `complex_portal_evidence_codes`, `humap3_complex_count`, `humap3_best_tier` |

`crosslink_match_ppi` and `ppi` are rebuilt by `refresh_ppi_index`, which runs after
`sync_reference_ppis.py` and after every `sync_result_database.py` import
(`python scripts/ppi_index.py` rebuilds them on demand).

Views:

| View | Returns |
|---|---|
| `ppi_by_protein` | One row per (protein, partner), both orientations of each `ppi` row, for lookups by a single accession |
| `ppi_relink_detail` | One row per ReLink observation of a pair, with PXD, taxid, peptides, positions, `xi_score`, charge, source file and scan |
| `ppi_reference_detail` | One row per reference complex containing a pair, with source, release, complex, tier or evidence code, and member count |

---

## 9. NCEMS XP tables

`xp_calculation`, `xp_model_result`, `xp_observation` and `xp_unmatched_observation` hold
chemistry-aware crosslink-distance scoring of AF3 models. They are written by
`scripts/import_xp_database.py` (existing results are never replaced), not by the catalog sync, and
are outside the main pipeline. `xp_observation.crosslink_match_id` refers to `crosslink_match`; the
snapshot export reads these tables when they exist.

---

## 10. Importer behaviour

- **Discovery.** PXD directories under `storage.base_dir` (`--data-dir` overrides) named `PXD<digits>`.
  Select with `--pxd` (names or masks), `--pxd-file`, `--all` or `--exclude-pxd`.
- **Incremental import.** A PXD is skipped when a run with its current `source_signature` exists;
  `--force` re-imports. Each import is one transaction.
- **Outputs.** `--dry-run` lists what would be imported. `--static-snap` writes
  `web/results-explorer/data/catalog.json` from the database; `--snapshot-only` writes it without
  importing. Always use `--snapshot-only --static-snap` without `--pxd` to regenerate the website
  snapshot, because a snapshot written alongside `--pxd` contains only those PXDs.
- **Schema version.** `catalog_schema_version` holds a single row; the current version is 1 and the
  tables are created with `CREATE TABLE IF NOT EXISTS`.

## 11. Example queries

The accepted crosslinker answer for a PXD:

```sql
SELECT p.accession, r.value_json, r.confidence, r.evidence_quote
FROM project p
JOIN pipeline_run pr ON pr.project_id = p.project_id
JOIN llm_output o ON o.pipeline_run_id = pr.pipeline_run_id
JOIN llm_response r ON r.llm_output_id = o.llm_output_id
WHERE p.accession = 'PXD031997' AND r.field_key = 'comment[cross-linker]';
```

FDR-passing crosslink matches per PXD and taxid:

```sql
SELECT p.accession, sr.taxid, count(*) AS crosslink_matches
FROM crosslink_match cm
JOIN mzid_document d ON d.mzid_document_id = cm.mzid_document_id
JOIN search_run sr ON sr.search_run_id = d.search_run_id
JOIN pipeline_run pr ON pr.pipeline_run_id = sr.pipeline_run_id
JOIN project p ON p.project_id = pr.project_id
GROUP BY p.accession, sr.taxid
ORDER BY crosslink_matches DESC;
```

Everything known about one protein pair (lower accession first):

```sql
SELECT * FROM ppi WHERE accession_a = 'O15392' AND accession_b = 'Q53HL2';
SELECT * FROM ppi_reference_detail WHERE accession_a = 'O15392' AND accession_b = 'Q53HL2';
```

Partners of one protein with ReLink support and a reference complex:

```sql
SELECT partner, relink_match_count, relink_project_count, humap3_best_tier, complex_portal_complex_count
FROM ppi_by_protein
WHERE accession = 'Q53HL2' AND relink_match_count > 0
ORDER BY relink_match_count DESC;
```
