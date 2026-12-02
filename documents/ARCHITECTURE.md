# xHAMLET Architecture

How a PRIDE accession (PXD) becomes metadata, a ReLink crosslink search, a database entry,
AlphaFold3 inputs, and a website page. This is the end-to-end description of how the pipeline
works **today**; per-topic detail lives in the documents linked at the end.

Verified against the code on 2026-12-01 (`src/pxd_enhancer/extractor.py`, `raw_processor.py`,
`relink_runner.py`, `xi_config_generator.py`, `scripts/`). If you change pipeline behaviour, update
this file in the same change.

---

## 1. The big picture

```
src/main.py  ──►  PXDMetadataEnhancer.process_pxd()  (10 stages, section 2)
                          │
                          ▼
                  store/<PXD>/   cache + results (pride/, pmc/, llm/, sdrf/, configs/,
                          │      relink/, search_results/, enhanced/metadata.json)
      ┌───────────────────┼─────────────────────────────┐
      ▼                   ▼                             ▼
scripts/sync_result_    scripts/export_linear_      scripts/prepare_af3_ppi_jobs.py
database.py             website.py                  (reads the catalog; writes AF3 jobs)
SQLite catalog          web/results-explorer/             │
 + PPI index            data/ linear pages                ▼
      │                                              AF3 runs (submitted by hand)
      └─► --static-snap ─► data/catalog.json                │
                                                            ▼
                                        scripts/promote_af3_predictions.py
                                        → store/<PXD>/af3_predictions/ → next catalog sync
```

Everything a stage produces is cached in `store/<PXD>/` and reused on the next run unless
`--force-refresh` is given. The directory layout is documented in
[STORE_LAYOUT.md](STORE_LAYOUT.md).

---

## 2. Per-PXD pipeline (`process_pxd`)

Each stage records a status in `result["stages"]`, which ends up in `enhanced/metadata.json`.
Earlier results stay in the store when a later stage fails. A failed PRIDE fetch (stage 1) raises
and ends the PXD immediately.

| # | Stage | What it does | Output (under `store/<PXD>/`) | Status key | Skip / control |
|---|---|---|---|---|---|
| 1 | PRIDE fetch | Project metadata and the file list with FTP URLs and sizes | `pride/project_details.json` | `pride` | Cached; `--force-refresh` |
| 2 | Publication | PMID → PMCID → PMC full text. If PRIDE has no PMID but has a DOI, NCBI is searched by DOI (only when `NCBI_EMAIL` is set) | `pmc/full_text.json` (+ `ncbi/` lookup cache) | `publication` (`success`, `failed`, `skipped_no_pmid`) | Without a publication the LLM uses PRIDE text only |
| 3 | RAW processing | Download RAW files, extract instrument metadata, convert to mzML for assessment | `work/` (RAW, mzML), `assessment/<raw>-metadata.json` | `raw_processing` (`success`, `partial`, `skipped_*`) | `--no-download`, `--skip-spectral`, `--clean-raw`, `--clean-mzml`, `--limit`, `--nproc`, `--download-backend` |
| 4 | Spectral merge | Merge instrument metadata, mzML assessor output, PRIDE and publication data | `assessment/spectral_summary.json` | `spectral_merge` (`success`, `success_cached`) | A cached `spectral_summary.json` is loaded instead of rebuilt (`success_cached`) |
| 5 | LLM extraction | Query the LLM with the enabled prompt files over the publication and PRIDE text | `llm/responses.json` | `llm` | `--prompts`, `--model`, `--llm-base-url` |
| 6 | SDRF generation | Write a crosslinking SDRF, one row per RAW file | `sdrf/<PXD>.sdrf.tsv` | `sdrf` | `--skip-sdrf` |
| 7 | SDRF validation | `parse_sdrf validate-sdrf --template crosslinking` (120 s timeout) | warnings in `enhanced/metadata.json` | `sdrf_validation` (`success`, `success_with_warnings`, `failed`, `failed_timeout`, `skipped_not_installed`) | Skipped if no SDRF |
| 8 | Xi configs | Generate xiSEARCH crosslinking and linear configs | `configs/xi_crosslinking[_<chem>].conf`, `configs/xi_linear[_<chem>].conf` | `xi_configs` | `--skip-xi` |
| 9 | ReLink | Run the ReLink Nextflow pipeline (see section 3) | `relink/…`, `search_results/…` | `relink` (`success`, `partial`, `failed`, `skipped_*`) | Opt-in: `--relink` |
| 10 | Final save | Merge everything into one record | `enhanced/metadata.json` | `compilation` | Always |

### Details that are easy to get wrong

- **ZIP-only projects (after stage 1).** If the PRIDE file list has no `.raw` files but has `.zip`
  archives, they are downloaded with `aria2c`, unzipped with `unzip`, and the extracted RAW files
  are appended to the file list. They are flagged `extractedFromArchive`, which makes ReLink
  treat them as having no verifiable PRIDE size, so ReLink skips them (section 3).
- **Stage 3.** Downloads use `aria2c` (multi-connection) or `wget` (one connection per file),
  chosen by `--download-backend` or `$XHAMLET_DOWNLOAD_BACKEND`. Failed downloads retry with
  exponential backoff; repeated consecutive failures trigger a cooldown, and too many cooldowns
  without a success abort the download phase. Phase 1 (download, metadata, mzML) runs per file with
  up to `--nproc` threads; phase 2 runs `mzML_assessor` over all mzML files unless
  `--skip-spectral`. Every RAW file is assessed (file clustering was removed).
- **`--relink` changes stage 3.** It forces `clean_raw=False` so RAW files stay for ReLink, and it
  requires RAW files to exist (`require_raw`). Temporary assessment mzML files are deleted just
  before ReLink starts.
- **Stage 5.** `configs/config.yaml` (loaded with `--config`; see [PXD_ENHANCER_README.md](PXD_ENHANCER_README.md#2-configuration)) enables eight prompt files (`disease_treatment`,
  `factor_values`, `ms_acquisition`, `organism_sample`, `sample_attributes`,
  `sample_preparation`, `xlms_conditions`, `xlms_reagents`). A ninth, `condensate_detection`,
  exists but is not enabled by default. The answers are cached in `responses.json`. The LLM
  endpoint is OpenRouter when `OPENROUTER_API_KEY` is set, otherwise OpenAI with `OPENAI_API_KEY`;
  the default model is set in `configs/config.yaml`.
- **Stage 6.** One row per `.raw` file. Column values are taken in priority order: spectral
  summary, LLM responses, PRIDE metadata, publication metadata (`sdrf_writer.py`).
- **Stage 8.** One crosslinker named → `xi_crosslinking.conf` / `xi_linear.conf`. Several named →
  one independent pair per chemistry with a `_<chemistry>` suffix; a chemistry that cannot be
  configured is skipped with a warning and the stage fails only if none works. A crosslinker whose
  definition has `xi_class: NeedsVerification` is rejected on purpose; see
  [XI_CONFIG_GENERATOR_SUMMARY.md](XI_CONFIG_GENERATOR_SUMMARY.md).

---

## 3. Stage 9: ReLink in detail

ReLink (`tools/relink`, a Nextflow pipeline run through `ReLinkRunner` in
`src/pxd_enhancer/relink_runner.py`) runs xiSEARCH, recalibration and xiFDR.

**Preconditions.** Stage 9 runs only if the SDRF exists (stage 6 succeeded) and the Xi configs were
generated (stage 8 succeeded); otherwise the status is `skipped_no_sdrf` or `skipped_no_xi_configs`.

**RAW selection.** A RAW file is eligible only if its local size equals the positive
`fileSizeBytes` PRIDE lists and no partial-download marker remains. Ineligible files are skipped
with a warning. If none is eligible, ReLink fails. If some are skipped, the run continues and the
status is `partial`, with `relink_input_coverage` recording selected, eligible and skipped files in
`enhanced/metadata.json`. A partial run exits successfully but is not a complete search of the
dataset.

**What is run.** ReLink runs once for every combination of
*organism (taxid) × crosslinker chemistry*, always over the full set of selected RAW files:

- **Taxids** come from the SDRF organism columns (`NCBITaxon:` accessions). `--force-taxid N`
  replaces them with the single taxid `N`. With no organism in the SDRF the default is 9606.
- **Chemistries** come from the dataset-level LLM answer. A chemistry that the definitions file
  does not know is skipped with a warning; if none is supported the stage raises an error. A
  chemistry whose definition is `NeedsVerification` also fails (section 2, stage 8).
- Each combination writes to `relink/taxid_<id>/<chemistry>/` with its own filtered SDRF
  (rows restricted to the eligible RAW files), a chemistry-specific Xi config pair, and
  `results/`.

**FASTA.** All FASTA files PRIDE supplies for the project (suffix `.fa`, `.fas` or `.fasta`, case
insensitive) are concatenated in filename order into `combined_pride_<digest>.fasta`. A UTF-8 BOM and
Windows line endings are normalized first; a file that does not start with `>` raises an error, and
duplicate file names are rejected. One supplied file is used directly. If
PRIDE supplies none, the reviewed UniProt proteome for the taxid is used. UniProt downloads go
through a cache shared by all runs (`reference_data/uniprot_fasta/`, overridable with
`XHAMLET_UNIPROT_FASTA_CACHE`), guarded by a file lock and restarted if the stream breaks; the
per-PXD `relink/fasta/taxid_<id>.fasta` is a hard link (or copy) of the cached file.

**How Nextflow is launched.** `nextflow run tools/relink -profile <profile> --search_engine xisearch
--input … --fasta … --root_folder … --xi_linear_config … --xi_crosslink_config … --outdir …`, with
`-resume` when `--relink-resume` is set, `-work-dir`/`-qs` from `--relink-work-dir` and
`--relink-queue-size`, and the following extra configs:

- under Slurm (`SLURM_JOB_ID` set): `assets/relink_slurm_resources.config`, which runs tasks locally
  inside the allocation, one at a time, using 85% of the allocated memory, with xiSEARCH's Java
  heap set to 80% of its task memory;
- with the `singularity` profile: `assets/nextflow_singularity_docker_pull.config`, which pulls
  containers through `docker://`.

Each run gets its own `.nextflow-run` launch directory so concurrent runs do not share Nextflow
history. Live output goes to `results/.nextflow-run/<run_name>.stdout.log`. After every run,
`nextflow clean <run> -f` is executed in that launch directory (this deletes the run's Nextflow
work files). The xiFDR link FDR is the ReLink default (`link_fdr = 5` in
`tools/relink/nextflow.config`).

**After the searches.** `relink_runner.py` invokes `scripts/export_search_results.py`, which
writes compact rank-1 CSVs (linear, crosslink and a scan map), each strictly below 50 MB, to
`store/<PXD>/search_results/`. A failed group makes the stage `failed`.

Typical failure modes are tracked in `logs/failures.log`.

---

## 4. Batch execution (Slurm)

- `src/job_scripts/gen_slurm_per_pxd.py` renders one Slurm script per PXD from
  `assets/templates/xHAMLETfull.slurm` (16 CPUs, 128 GB, 7 days; `--force-taxid 9606`), and can submit
  them in batches, optionally chained so only N run at once (`--max-concurrent`).
- `scripts/build_relink_retry_array.py` builds a retry manifest (PXDs that were submitted or
  cancelled, are not complete, not queued, and not excluded; xiSEARCH divide-by-zero failures
  are skipped) and `assets/slurm/remaining394/retry_array.slurm` reruns those per-PXD scripts as a
  Slurm array.
- Some per-PXD scripts (the retry set from December 2026) run on `/scratch/ims86/xhamlet/<PXD>/`
  and copy results back to `store/<PXD>/` on exit, excluding RAW, mzML and Nextflow work. The
  shared template does not do this yet. See [OPERATIONS.md](OPERATIONS.md).

---

## 5. Result catalog and website

`scripts/sync_result_database.py` imports `store/<PXD>/` into a SQLite catalog
(`xhamlet-results.sqlite3`; PostgreSQL with `--database-url`): projects, LLM outputs and
responses, search runs and their inputs, crosslink matches, and the mzIdentML source document
tables (table list in [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md)). It is
incremental: a PXD is skipped when a run with the same source signature is already recorded
(`--force` re-imports).
After an import it rebuilds the **PPI index** (`scripts/ppi_index.py`), a normalized table of every
protein pair seen in ReLink or in the reference databases, so one lookup returns the ReLink
observations and the Complex Portal / hu.MAP 3.0 annotations for a pair.
`scripts/sync_reference_ppis.py` loads the reference data.

The website is static (`web/results-explorer/`). `sync_result_database.py --snapshot-only
--static-snap` regenerates `data/catalog.json` from the database, and
`scripts/export_linear_website.py` publishes paged linear-search data. GitHub Pages deploys the folder
when `main` is pushed. Details: [RESULT_CATALOG_AND_EXPLORER.md](RESULT_CATALOG_AND_EXPLORER.md) and
[DATABASE_SCHEMA.md](DATABASE_SCHEMA.md).

---

## 6. AlphaFold3 predictions

`scripts/build_af3_ppi_jobs.py` reads passing, non-decoy inter-protein crosslink pairs from the
catalog and writes, for each pair, a two-chain AF3 job JSON and a Slurm script that runs the AF3
data pipeline and then inference (GPU partition, `gpu:a100:1` by default). `scripts/prepare_af3_ppi_jobs.py` wraps the sync and the builder for a list of
completed PXDs with the cohort defaults: each UniProt pair is predicted once across all PXDs, only pairs
below 1200 combined residues are queued, and ambiguous pairs are expanded (`--no-expand-ambiguous`
to skip). It writes a command list and a companion table of the ReLink crosslinks behind each
pair, and does not submit anything. `scripts/promote_af3_predictions.py` copies finished models into
`store/<PXD>/af3_predictions/`, and the next catalog sync records them. An optional structural scoring step (NCEMS XP, `tools/ncems-xp`) scores crosslink distances on the promoted
models; `scripts/import_xp_database.py` stores the results in the `xp_*` catalog tables
(see [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md#9-ncems-xp-tables)).

---

## 7. Module map (`src/pxd_enhancer/`)

| Module | Role |
|---|---|
| `extractor.py` | `PXDMetadataEnhancer`: the 10-stage orchestrator |
| `pride_client.py`, `pmc_client.py`, `ncbi_client.py` | PRIDE, PubMed Central and NCBI Entrez access |
| `data_store.py` | Cached JSON storage under `store/<PXD>/` |
| `raw_processor.py` | RAW download, size verification, ThermoRawFileParser, mzML conversion, assessor |
| `assessor_runner.py`, `src/assessor/` | Spectral summary merge and the mzML assessor |
| `llm_client.py`, `prompt_templates.py` | LLM access (OpenRouter or OpenAI) and prompt files |
| `ontology_mapper.py`, `ols_client.py` | SDRF ontology term mapping and OLS4 lookups |
| `sdrf_writer.py` | Crosslinking-template SDRF |
| `xi_config_generator.py` | Crosslinker definitions → xiSEARCH configs |
| `relink_runner.py` | ReLink: RAW/FASTA selection, per-group Nextflow runs, UniProt cache |
| `config.py` | YAML configuration |

External tools: `thermorawfileparser`, `aria2c` or `wget`, `nextflow`, `java`, `singularity`,
`parse_sdrf` (optional), and the LLM API key. `main.py` exits with status 1 if any requested PXD raised an
error or (with `--relink`) ended with ReLink status `failed`.

## 8. Related documents

| Document | Purpose |
|---|---|
| [`README.md`](../README.md) | Setup, commands, CLI reference |
| [STORE_LAYOUT.md](STORE_LAYOUT.md) | What is in `store/<PXD>/` and what git tracks |
| [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md) | Catalog tables |
| [RESULT_CATALOG_AND_EXPLORER.md](RESULT_CATALOG_AND_EXPLORER.md) | Catalog sync and the static website |
| [XI_CONFIG_GENERATOR_SUMMARY.md](XI_CONFIG_GENERATOR_SUMMARY.md) | Crosslinker definitions and Xi configs |
| [PXD_ENHANCER_README.md](PXD_ENHANCER_README.md) | `pxd_enhancer` module reference |
| [OPERATIONS.md](OPERATIONS.md) | Running batches, retries and troubleshooting |
