# xHAMLET: Crosslinking Mass Spectrometry Metadata Pipeline

https://github.com/NCEMS/XLMS-PPI-working-group

xHAMLET takes PRIDE crosslinking mass spectrometry (XL-MS) projects through metadata
extraction, a ReLink crosslink search, a result catalog, AlphaFold3 inputs and a static results
website. For each PXD it produces:

- structured metadata extracted from PRIDE and the publication with an LLM;
- an SDRF file (crosslinking template);
- xiSEARCH configuration files, one pair per crosslinker chemistry;
- with `--relink`, ReLink crosslink and linear search results and compact CSV exports.

Downstream of the per-PXD pipeline, the repository also builds a SQLite result catalog (with an
index of protein pairs checked against hu.MAP 3.0 and Complex Portal), AlphaFold3 job files for
crosslink-supported pairs, and the data for the results website.

## What The Pipeline Does

For each PXD accession, `src/main.py` runs ten stages:

1. PRIDE metadata fetch (including ZIP-archive RAW extraction when PRIDE lists no `.raw` files)
2. Publication fetch (PMID → PMCID, with a DOI fallback)
3. Raw processing (download, ThermoRawFileParser metadata, mzML conversion and mzML assessor)
4. Spectral merge (ThermoRawFileParser, mzML assessor, PRIDE and publication data)
5. LLM metadata extraction
6. SDRF generation
7. SDRF validation
8. Xi config generation
9. ReLink (opt-in with `--relink`)
10. Final metadata save

Every stage caches its result under `store/<PXD>/` and later runs reuse it unless
`--force-refresh` is given.

## Documentation

| Document | Purpose |
|---|---|
| [documents/ARCHITECTURE.md](documents/ARCHITECTURE.md) | End-to-end description: stages, ReLink, database, website, AF3 |
| [documents/OPERATIONS.md](documents/OPERATIONS.md) | Running batches on Slurm, retries, scratch, status checks, publishing |
| [documents/PXD_ENHANCER_README.md](documents/PXD_ENHANCER_README.md) | `pxd_enhancer` Python module reference and configuration |
| [documents/XI_CONFIG_GENERATOR_SUMMARY.md](documents/XI_CONFIG_GENERATOR_SUMMARY.md) | Crosslinker registry, Xi configs, adding a crosslinker |
| [documents/STORE_LAYOUT.md](documents/STORE_LAYOUT.md) | What is in `store/<PXD>/` and what git tracks |
| [documents/DATABASE_SCHEMA.md](documents/DATABASE_SCHEMA.md) | Result catalog tables and views |
| [documents/RESULT_CATALOG_AND_EXPLORER.md](documents/RESULT_CATALOG_AND_EXPLORER.md) | Catalog sync and the static website |
| [documents/analysis/](documents/analysis) | Dated analyses and design proposals (not maintained as current documentation) |

## Quick Start

### 1) Environment setup (Conda recommended)

```bash
# Installs Miniconda in ~/miniconda3 automatically when conda is unavailable.
bash src/setup.sh

# Create and activate the environment, then rerun setup to install dependencies.
source ~/miniconda3/etc/profile.d/conda.sh
conda create -n xhamlet python=3.11 -y
conda activate xhamlet
bash src/setup.sh
```

`src/setup.sh` installs Miniconda in `~/miniconda3` when `conda` is unavailable. With an active conda environment, it installs the `aria2c` downloader, ThermoRawFileParser, Java, a ReLink-compatible Nextflow 25.04 release, all Python dependencies, synchronizes the pinned ReLink submodule, and initializes `configs/config.yaml` from `config.yaml.sample` if it does not exist. Set `MINICONDA_PREFIX` to use another installation directory.

Alternative (venv):

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Set credentials:

```bash
export OPENROUTER_API_KEY="your-openrouter-key"   # or OPENAI_API_KEY; OpenRouter is used when set
export NCBI_EMAIL="you@example.org"               # optional; enables the DOI publication fallback
export NCBI_API_KEY="your-ncbi-key"                # optional; higher NCBI rate limit
```

### 2) Verify config file in configs/

```bash
mkdir -p configs
cp config.yaml.sample configs/config.yaml
```

If you used `bash src/setup.sh`, this file is already created. Edit `configs/config.yaml` for model, paths, and defaults.

### 3) Run one PXD

```bash
python src/main.py --pxd PXD042173 --config configs/config.yaml --verbose
```

### 4) Batch run from TSV

```bash
python src/main.py --pxd-file assets/crosslinking_datasets_list.tsv --config configs/config.yaml
```

Dataset lists in `assets/` (rows excluding the header): `crosslinking_datasets_list.tsv` (1,045),
`crosslinking_datasets_true_subset.csv` (474), `crosslinking_datasets_confident_subset.csv` (535),
`crosslinking_datasets_curated_subset.csv` (142) and
`crosslinking_datasets_currated_and_confidence_112test_subset.csv` (112, the curated PXDs that are also
in the confident subset). `--pxd-file` reads a **tab-separated** file with an `Accession` column (any
case; `#` comment lines are skipped), so it works with the `.tsv` list but not with the comma-separated
`.csv` subsets. The Slurm generator accepts CSV files with an `accession`, `PXD` or `PXDs` column, or a
headerless list of PXDs.

### 5) One Slurm job per PXD (ROAR)

`assets/templates/xHAMLETfull.slurm` runs the whole pipeline, including ReLink with Singularity, in one
CPU allocation per PXD (partition `basic`, account `ncems_cr_default`, 16 CPUs, 128 GB, seven days;
`--force-taxid 9606`). `src/job_scripts/gen_slurm_per_pxd.py` renders it for a list of PXDs and can
submit the jobs in batches or in throttled chains:

```bash
export OPENROUTER_API_KEY=...        # exported before sbatch; never written into the scripts
python src/job_scripts/gen_slurm_per_pxd.py \
  assets/templates/xHAMLETfull.slurm \
  assets/crosslinking_datasets_confident_subset.csv \
  -o assets/slurm/my_batch --count 50 --sort-by-raw-count --max-concurrent 5 --submit
```

Results go to `store/<PXD>/` ([layout](documents/STORE_LAYOUT.md)). The submission manifest records
that Slurm accepted a job, not that the pipeline succeeded. Retry arrays, the scratch-disk workflow,
download behaviour, ReLink resource settings, status checks and the post-run steps (search exports,
catalog sync, website snapshot) are in [documents/OPERATIONS.md](documents/OPERATIONS.md).

## User Interface: Main CLI Commands

Single accession:

```bash
python src/main.py --pxd PXD042173 --config configs/config.yaml
```

Multiple accessions:

```bash
python src/main.py --pxd PXD017620 PXD042173 --config configs/config.yaml
```

Use cached data (skip fresh Stage 3-4 work):

```bash
python src/main.py --pxd PXD042173 --config configs/config.yaml --no-download
```

SDRF-only regeneration from cache:

```bash
python src/main.py --pxd PXD042173 --config configs/config.yaml --sdrf-only
```

Run ReLink:

```bash
python src/main.py --pxd PXD042173 --config configs/config.yaml --relink --relink-profile js2-m3-xl --relink-resume
```

Use a profile matching the installed container runtime: `docker`, `singularity`, or `apptainer`. The `js2-m3-medium` and `js2-m3-xl` profiles run ReLink through Docker with JS2 resource limits.

### ReLink Resource Defaults

- Native Conda runs (`--relink-profile conda`) add `assets/relink_local_resources.config`: xiSEARCH capped
  at 32 CPUs and 64 GB, based on successful one-RAW PXD042173 runs.
- Under Slurm, `assets/relink_slurm_resources.config` is added automatically: tasks run locally inside
  the allocation, one at a time, within the allocated CPUs and 85% of its memory, with the xiSEARCH Java
  heap at 80% of its task memory.
- `js2-m3-medium` caps xiSEARCH, recalibration and xiFDR at 8 CPUs and 24 GB (Docker). `js2-m3-xl` gives
  xiSEARCH 96 GB with an 80 GB heap at up to 32 CPUs, recalibration 96 GB and xiFDR 64 GB (Docker).
- Container profiles: `docker`, `singularity` (default) or `apptainer`.
- `--relink-resume` passes `-resume` to Nextflow.

When a recognized quenching reagent is present in the extracted metadata, the Xi crosslinking config adds
its crosslinker-specific mono-quench variable modification on lysine (the only residue defined for any
quencher) in addition to methionine oxidation; without a recognized quencher these are omitted.

**Search database.** If PRIDE supplies `.fa`, `.fas` or `.fasta` files (the suffix check is case
insensitive), all of them are downloaded and, when there are several, concatenated in filename order into
one `combined_pride_<digest>.fasta`; a file that does not start with `>` stops the search. Without
supplied FASTAs the reviewed UniProt proteome for the taxid is used, from a cache shared by all runs
(`reference_data/uniprot_fasta/`, override with `XHAMLET_UNIPROT_FASTA_CACHE`). **Searches:** ReLink runs
once per organism × crosslinker chemistry, never mixing chemistries in one search; `--force-taxid`
replaces the SDRF organisms with a single taxid. Details: [ARCHITECTURE.md](documents/ARCHITECTURE.md).

## CLI Reference (`python src/main.py`)

Always pass `--config configs/config.yaml`; without it the built-in defaults apply (see
[documents/PXD_ENHANCER_README.md](documents/PXD_ENHANCER_README.md#2-configuration)).

**Selection and configuration**

| Flag | Meaning |
|---|---|
| `--pxd PXD [PXD ...]` | Accessions to process |
| `--pxd-file TSV` | Tab-separated file with an `Accession` column (any case; `#` comment lines skipped) |
| `--config YAML` | Configuration file |
| `--data-dir DIR` | Store root; overrides `storage.base_dir` |
| `--prompts-dir DIR` | Prompt directory; overrides `prompts.dir` |
| `--prompts KEY [KEY ...]` | Stage 5 prompts to run (default: `prompts.enabled`, else every prompt file) |
| `--model NAME` | LLM model; overrides `llm.model` |
| `--llm-base-url URL` | LLM API base URL; overrides `llm.base_url` (auto-detects OpenRouter or OpenAI when unset) |
| `--force-refresh` | Recompute and refetch instead of using caches |
| `--force-taxid TAXID` | Run ReLink for this single NCBITaxon ID instead of the SDRF organisms. A PRIDE-supplied FASTA is still used when present; the taxid then names the run directory and selects the UniProt FASTA when none is supplied |

**Stage selection**

| Flag | Meaning |
|---|---|
| `--no-download` | Skip stages 3 and 4 (RAW download, ThermoRawFileParser, mzML assessor) |
| `--skip-spectral` | Skip only mzML conversion and the assessor (download and metadata JSON still run) |
| `--skip-sdrf` | Skip stage 6 |
| `--skip-xi` | Skip stage 8 |
| `--relink` | Run stage 9 (ReLink); also keeps `.raw` files, overriding `--clean-raw` |
| `--sdrf-only` | Generate and validate the SDRF from cached data only (stages 6 and 7) |

**Raw processing**

| Flag | Default | Meaning |
|---|---|---|
| `--limit N` | all | Only the first N RAW files per PXD |
| `--nproc N\|auto` | `1` | Parallel workers for download and ThermoRawFileParser within one PXD; `auto` is `floor(cpu_count / number of PXDs)`, minimum 1 |
| `--download-backend {aria2c,wget}` | `$XHAMLET_DOWNLOAD_BACKEND` or `aria2c` | wget uses one connection per file |
| `--aria2c-connections N` | `16` | aria2c connections per file; ignored with wget |
| `--clean-raw` | off | Delete each `.raw` right after ThermoRawFileParser |
| `--clean-mzml` | off | Delete `.mzML` files from `work/` after the assessor |

**ReLink**

| Flag | Default | Meaning |
|---|---|---|
| `--relink-profile NAME` | `singularity` | Nextflow profile: `docker`, `singularity`, `apptainer`, `conda`, `js2-m3-medium`, `js2-m3-xl` |
| `--relink-resume` | off | Pass `-resume` to Nextflow |
| `--relink-work-dir DIR` | `relink.work_dir` in the config | Nextflow work directory (`-work-dir`) |
| `--relink-queue-size N` | Nextflow default | Maximum concurrent Nextflow tasks (`-qs`) |

**Utilities and logging**

| Flag | Default | Meaning |
|---|---|---|
| `--create-prompts` | | Write default prompt files into `--prompts-dir` and exit |
| `--list-prompts` | | List prompts in `--prompts-dir` and exit |
| `--save-config PATH` | | Write the effective configuration and exit |
| `--log-file FILE` | `pxd_enhancer.log` | Log file; `''` disables file logging |
| `--verbose` | off | DEBUG logging with tracebacks |

`--create-prompts` and `--list-prompts` read `--prompts-dir` (not the YAML), so pass it explicitly, for
example `python src/main.py --list-prompts --prompts-dir prompts`.
The process exits with status 1 if any PXD raised an error or, with `--relink`, ended with ReLink status
`failed`.

## Configuration

`python src/main.py` loads a YAML file only when `--config` is given (use `configs/config.yaml`;
create it from `config.yaml.sample`, which `src/setup.sh` does). The CLI reads these keys:

| Key | Purpose |
|---|---|
| `storage.base_dir` | Store root (`./store`) |
| `prompts.dir` | Prompt files (`./prompts`) |
| `prompts.enabled` | Default Stage 5 prompt list |
| `llm.model`, `llm.base_url` | Model and API endpoint |
| `relink.work_dir` | Default `--relink-work-dir` |

Other keys in the sample file (for example `llm.temperature`) are not read by the CLI. Details and the
Python API: [documents/PXD_ENHANCER_README.md](documents/PXD_ENHANCER_README.md).

### Prompts

Stage 5 runs, in order of precedence: `--prompts`, else `prompts.enabled`, else every `.txt` file in the
prompts directory. `configs/config.yaml` enables eight of the nine files in [prompts](prompts):
`disease_treatment`, `factor_values`, `ms_acquisition`, `organism_sample`, `sample_attributes`,
`sample_preparation`, `xlms_conditions` and `xlms_reagents`. `condensate_detection` is not enabled by default.

## Output Layout

Each accession gets `store/<PXD>/` (`storage.base_dir`): `pride/`, `pmc/`, `ncbi/`, `llm/`,
`assessment/`, `sdrf/`, `configs/` (`xi_crosslinking[_<chem>].conf`, `xi_linear[_<chem>].conf`),
`enhanced/metadata.json`, and with ReLink `relink/`, `search_results/` and later `af3_predictions/`.
RAW files live in the ignored `work/` directory. The full layout, file contents and git-tracking
policy are in [documents/STORE_LAYOUT.md](documents/STORE_LAYOUT.md).

## Result Catalog

Create or update the local SQLite result catalog and generate the static
results-explorer snapshot:

```bash
python scripts/sync_result_database.py \
	--config configs/config.yaml \
	--all \
	--static-snap
```

This writes `xhamlet-results.sqlite3` locally and generates
`web/results-explorer/data/catalog.json`. See
[documents/RESULT_CATALOG_AND_EXPLORER.md](documents/RESULT_CATALOG_AND_EXPLORER.md)
for PostgreSQL and publishing options.

## Crosslinker Reagent Coverage (2026-10-14 snapshot)

A full reanalysis of all 1,045 PXDs in `assets/crosslinking_datasets_list.tsv`
found the following crosslinker-extraction/mapping breakdown (see
[documents/analysis/CROSSLINKER_EXTRACTION_FAILURE_ANALYSIS.md](documents/analysis/CROSSLINKER_EXTRACTION_FAILURE_ANALYSIS.md)
for the full per-PXD table and manual spot-check investigation, a dated 2026-10-14 snapshot):

| Status | PXDs | Notes |
|---|---:|---|
| **Usable now** — mapped to a verified DB entry with a real, mass-bearing Xi config | **474** | Ready for XiSearch/ReLink today; see `assets/crosslinking_datasets_true_subset.csv` below. |
| Mapped, but config has no mass (xi_class `NonCovalentBound`) | 61 | Reagent resolved (FA/Formaldehyde, Benzoyl, Click, photo-Met, photo-Leu), but the generated config line is `crosslinker:NonCovalentBound:Name:<name>` with no mass or linked residues, so these are not mass-defined crosslink searches and need separate interpretation. |
| Mapped to a DB entry still awaiting human chemistry verification (`NeedsVerification`) | 77 | Needs a chemist to confirm monoisotopic mass/chemistry before use (see `scripts/normalize_crosslinker_database.py`). |
| No valid crosslinker reagent identified | 433 | Mostly proximity-labeling (TurboID/BioID/APEX), native UV photo-crosslinking, natural/enzymatic crosslinks, or a non-XL-MS study altogether — see the analysis doc for the full breakdown. |
| **Total** | **1,045** | |

The registry has changed since this snapshot (for example `sulfo-SBP` now has a definition), so the
counts are historical; the current registry is described in
[documents/XI_CONFIG_GENERATOR_SUMMARY.md](documents/XI_CONFIG_GENERATOR_SUMMARY.md).

**[assets/crosslinking_datasets_true_subset.csv](assets/crosslinking_datasets_true_subset.csv)**
is the curated subset of 474 PXDs confirmed to have a fully usable,
mass-bearing crosslinker configuration — the recommended starting point for
any downstream ReLink/search work.

## AlphaFold3 PPI Structure Prediction

For crosslink-supported protein-protein interactions found in the result
catalog, xHAMLET can generate and submit AlphaFold3 (AF3) two-chain complex
predictions with a single wrapper script,
[scripts/build_af3_ppi_jobs.py](scripts/build_af3_ppi_jobs.py). This is
separate from the upstream colleague-provided AF3 `run.sh` helper
(`/storage/group/RISE/toShare/AF3/run.sh`), which only builds single-chain
jobs by splitting each FASTA record independently and cannot predict
complexes.

### 1) Build the result catalog

```bash
python scripts/sync_result_database.py --pxd-file done_pxds.txt --data-dir store --database-path xhamlet-results.sqlite3
```

Select completed PXDs with `--pxd-file` (whitespace/comma-separated accessions,
with `#` comments) or `--pxd PXD031997 PXD041519`. Full-store synchronization
requires explicit `--all`; omitting a selection is an error. Progress is printed
immediately, including the selected count and PPI-index refresh.

### Quick start: one command for a list of completed PXDs

```bash
python scripts/prepare_af3_ppi_jobs.py --pxd-file done_pxds.txt
# or: python scripts/prepare_af3_ppi_jobs.py PXD031997 PXD041519
```

[scripts/prepare_af3_ppi_jobs.py](scripts/prepare_af3_ppi_jobs.py) checks that
each PXD has ReLink results, syncs just those PXDs into the result catalog,
and runs the builder below with the cohort defaults (each UniProt pair
predicted once across all PXDs, combined residues below 1200, ambiguous pairs
expanded). It writes `af3_ppi_jobs/shared/commands.txt` (one `sbatch` per
line) and `af3_ppi_jobs/shared/matches.tsv`; nothing is submitted. Use `--tag
NAME` to keep per-batch file names, `--total-residues-below N` to change the
cutoff, `--dry-run` to preview, and `--skip-sync` to reuse the catalog as is.
Other options (`--account`, `--mem`, `--time`, ...) are forwarded to the
builder. The manual steps are described below.

### 2) Generate AF3 job JSONs + Slurm scripts for validated PPI pairs

```bash
python scripts/build_af3_ppi_jobs.py \
	--database-path xhamlet-results.sqlite3 \
	--data-dir store \
	--out-dir af3_ppi_jobs \
	--expand-ambiguous \
	--account ncems_cr_default
```

For each unique, crosslink-supported protein pair found in the catalog,
`scripts/build_af3_ppi_jobs.py`:

1. Resolves both accessions to full-length sequences from the matching PXD's
   ReLink search FASTAs (every `<pxd_dir>/relink/fasta/*.fa*` file, including
   PRIDE-supplied and combined FASTAs).
2. Writes a two-chain AF3 job JSON (`<job_name>.json`).
3. Writes a ready-to-submit Slurm script (`<job_name>.slurm`) that runs the
   AF3 data-pipeline phase (CPU) followed by GPU inference for that one job,
   using the containers, weights, and databases installed under
   `/storage/icds/RISE/sw8/alphafold3/`.
4. Appends a row to `manifest.tsv` and a `sbatch` line to `submit_all.sh`
   (made executable) for convenience.

Key flags:

- `--complex-portal-only`: generate only catalog-indexed pairs present in Complex
  Portal, using the index's base-accession normalization. Use `--expand-ambiguous`
  to retain all candidate overlaps, without the raw-mapping expansion size cap.
- `--prediction-dir DIR...`: check manifests and completed models in existing
  job roots (default: `af3_ppi_jobs`), even before promotion into the store.
  Use `--dedupe-pairs` to also check promoted predictions across PXDs.
- `--sequence-fasta FILE...`: prefer exact-accession sequences from these files,
  falling back to the per-PXD search FASTAs. For base-accession Complex Portal
  jobs, the cached `reference_data/uniprot_fasta/taxid_9606_reviewed.fasta`
  provides canonical human sequences rather than arbitrarily choosing an isoform.
- `--pxd <accession_or_mask...>`: restrict to matching PXDs
- `--pair-file TSV`: generate only catalog-indexed pairs listed in a TSV with
  `accession_a`/`accession_b` columns, e.g. a negative-control set from
  `scripts/sample_negative_ppis.py`. That script draws ReLink pairs absent from
  both Complex Portal and hu.MAP 3.0, size-matched to a positive batch manifest
  (`--reference-manifest`, `--seed`), optionally restricted to listed PXDs
  (`--pxd-file`) and to accessions in `--sequence-fasta` (`--require-sequence-fasta`).
- `--min-supporting N`: minimum distinct supporting crosslinks required (default: 1)
- `--include-self-links`: also emit homodimer jobs
- `--expand-ambiguous`: enumerate candidate pairs when a crosslink's alpha/beta
  side maps to multiple accessions (e.g. homologous constructs/isoforms);
  such pairs are flagged `ambiguous=True` in the manifest since the true
  partner is unresolved
- `--partition`, `--gres`, `--cpus-per-task`, `--mem`, `--time`, `--account`:
  override the generated Slurm resource requests (defaults: `standard`
  partition, `gpu:a100:1`, 16 CPUs, 128G, 12:00:00)
- `--submit`: sbatch every generated job immediately instead of just writing
  the scripts
- `--dry-run`: report planned jobs without writing files
- `--total-residues-below N`: only queue pairs whose combined residue count is
  strictly below `N` (for example `1200`). Larger pairs stay in the manifest and
  matches file with status `too_large`, so nothing is dropped from the record.
- `--dedupe-pairs`: predict each unique UniProt accession pair once across all
  PXDs (matched on the accession IDs only, never on sequences or peptides). Jobs live under `<out-dir>/pairs/` with PXD-independent
  names (`<a>__<b>__<hash>`); every PXD observation in the matches file points
  at the shared job, and pairs that already have a prediction (a `model.cif` in
  the job directory or under `store/<PXD>/af3_predictions/`) get status
  `already_predicted` and no command.
- `--commands-file FILE`: also write one `sbatch "<script>"` command per line
  to `FILE`. Nothing is submitted; use it to pick which jobs to run.
- `--matches-file FILE`: companion TSV with one row per unique ReLink crosslink
  per PXD, keyed by `job_name` and `command_line` (the 1-based line in
  `--commands-file`, blank when the pair has no command). Columns: `pxd`,
  `job_name`, `status` (`ready`, `too_large`, `already_predicted`,
  `missing_sequence`), `command_line`,
  `uniprot_a`, `uniprot_b`, `peptide_a`, `peptide_b`, `positions_a`,
  `positions_b`, `protein_length_a`, `protein_length_b`, `total_residues`
  (system size = length A + length B), `max_xi_score`, `n_psms`, `ambiguous`.
  ReLink's mzIdentML carries no per-match p-value or q-value, so none is
  reported; passing matches are those inside xiFDR's configured link FDR
  (5% by default).

Accessions in `alpha_proteins`/`beta_proteins` come directly from the source
mzIdentML `DBSequence` accession attribute, not from FASTA parsing, so any
non-standard-looking accession (e.g. missing a UniProt prefix) reflects the
underlying search database rather than a parsing bug.

### 3) Submit AF3 jobs to Slurm

```bash
bash af3_ppi_jobs/submit_all.sh
```

Or submit an individual pair's job directly:

```bash
sbatch af3_ppi_jobs/<PXD>/<job_name>.slurm
```

### 4) Promote completed predictions into the store

The job wrapper leaves results in its job directory. Copy the best model,
confidence summary, rankings, and pair evidence into every associated PXD:

```bash
python scripts/promote_af3_predictions.py --manifest af3_ppi_jobs/complex_portal100/manifest.tsv
```

Shared jobs are resolved using the manifest's JSON paths (run from the repository
root). Failed jobs without a model are skipped; complete destinations are skipped
on subsequent runs. Large MSA archives and alternate samples remain in the job
directory. After promotion, sync only the affected PXDs into the catalog.

## Reference PPIs for Validation (hu.MAP 3.0 and Complex Portal)

Reference co-complex protein pairs are loaded into the result catalog for validating
crosslink-supported pairs:

```bash
python scripts/sync_reference_ppis.py            # fetch + load into xhamlet-results.sqlite3
python scripts/sync_reference_ppis.py --no-fetch # reuse files already in reference_data/
```

[scripts/sync_reference_ppis.py](scripts/sync_reference_ppis.py) downloads each source once
into `reference_data/<source>/<release>/` (with a `provenance.json` holding the URL,
SHA-256, license and citation), parses it, and writes `reference_source`,
`reference_complex`, `reference_complex_member`, and `reference_ppi` (one row per unordered
UniProt pair per source, lower accession first). Re-running is a no-op unless the file
changed or `--force` is given. SQLite is the default; `--database-url` selects PostgreSQL.

- **Complex Portal:** human, curated only (`9606.tsv`). `9606_predicted.tsv` is hu.MAP
  imported into Complex Portal, so it is not loaded.
- **hu.MAP 3.0:** the complexes file, all confidence tiers (1 = best, 6 = weakest); a pair's
  `best_tier` is the best tier among complexes containing it.
- Isoform and chain suffixes are removed (`Q13485-2` becomes `Q13485`); non-UniProt
  participants (sub-complexes, ChEBI, RNA) are dropped and counted in
  `reference_complex.dropped_participants`. Self pairs are not stored.
- Pairs mean **co-complex membership, not direct contact**, and the two sources are **not
  independent**: hu.MAP 3.0 was trained and tested on Complex Portal.
- Attribution is required (hu.MAP 3.0 is CC-BY).

### Looking up a PPI (ReLink + reference notations)

Every pair seen in ReLink **or** in a reference source gets one row in the `ppi` table
(unordered UniProt accessions, `accession_a < accession_b`), even if ReLink never saw it.
[scripts/ppi_index.py](scripts/ppi_index.py) rebuilds it, and it refreshes automatically
after `sync_reference_ppis.py` and `sync_result_database.py`:

```bash
sqlite3 -header -line xhamlet-results.sqlite3 "SELECT * FROM ppi WHERE accession_a='P84022' AND accession_b='Q13485'"
sqlite3 -header -column xhamlet-results.sqlite3 "SELECT * FROM ppi_reference_detail WHERE accession_a='P84022' AND accession_b='Q13485'"
sqlite3 -header -column xhamlet-results.sqlite3 "SELECT * FROM ppi_relink_detail    WHERE accession_a='P84022' AND accession_b='Q13485'"
```

- `ppi`: ReLink match / project counts and best xi score, plus Complex Portal and hu.MAP 3.0
  complex counts, evidence codes and best tier. ReLink-only and reference-only pairs both appear.
- `ppi_by_protein`: the same summary with one row per (`accession`, `partner`) in both
  orientations, so a protein is found with a single filter (see below).
- `ppi_relink_detail`: each ReLink observation (PXD, peptides and residue positions oriented to
  `accession_a`/`accession_b`, xi score, ambiguity flag).
- `ppi_reference_detail`: each reference complex containing the pair (source, release, complex
  ID and name, tier or evidence code).
- ReLink matches whose protein assignment is ambiguous are expanded to every candidate pair and
  flagged `is_ambiguous`; self pairs are excluded. Non-UniProt identifiers in a search database
  are kept as they are and will simply have no reference match.
- Reference sources cover **human** only, so ReLink pairs from other organisms (and from
  searches against a forced human database) will show no reference support.

**All records for one UniProt ID** (pairs store the lower accession in `accession_a`, so a
protein can be in either column; `ppi_by_protein` handles that):

```bash
# every partner, with ReLink and reference support
sqlite3 -header -column xhamlet-results.sqlite3 "SELECT * FROM ppi_by_protein WHERE accession='Q13485' ORDER BY relink_match_count DESC"
# every ReLink observation / every reference complex involving the protein
sqlite3 -header -column xhamlet-results.sqlite3 "SELECT * FROM ppi_relink_detail    WHERE accession_a='Q13485' OR accession_b='Q13485'"
sqlite3 -header -column xhamlet-results.sqlite3 "SELECT * FROM ppi_reference_detail WHERE accession_a='Q13485' OR accession_b='Q13485'"
```

## Troubleshooting

### Missing assessment/study_metadata.json

Check logs for mzML_assessor dependency/runtime failures.

Stage 3 assessor requires Python packages from requirements, including:
- `lxml`
- `pyteomics`
- `scipy`
- `matplotlib`

### No Xi configs

Check:
- `llm/responses.json` contents
- crosslinker parsing in `xlms_reagents` output
- errors from Stage 8 in logs

### ReLink skipped or failed

`stages.relink` in `enhanced/metadata.json` is `skipped_no_sdrf` or `skipped_no_xi_configs` when an
earlier stage did not succeed, `failed` when ReLink raised an error, and `partial` when some RAW files were
skipped. Common causes of failure:
- an unsupported or `NeedsVerification` crosslinker (no Xi config can be generated);
- no PRIDE-size-verified RAW file in `store/<PXD>/work/` (incomplete or archive-extracted files are skipped);
- a PRIDE FASTA that does not start with `>`;
- Nextflow profile, container or runtime issues, or the 20-hour ReLink process limit.

Failure triage for batch runs is in [documents/OPERATIONS.md](documents/OPERATIONS.md#7-checking-status).

## Analysis Notebook

The [subunit coverage notebook](src/analysis/subunit_xl_coverage.ipynb) uses
accepted catalog observations and their source mzIdentML files to compare
crosslinkable-residue coverage by UniProt subunit count. It uses the cached
reviewed FASTA and the [UniProt subunit annotation snapshot](assets/uniprot_9606_reviewed_subunits.tsv).
It also plots the subunit-count distribution of unique XL-associated proteins
and a linear-search baseline that includes zero coverage for proteins with no
accepted XL in the same completed search groups.
Plot 4 uses seven panels in one column with a shared x-axis (subunit counts
1–6). The top panel shows the fraction of linear-search proteins with zero
localized unique XLs; the others show the fraction with at least N.
Plot 5 is a stacked bar chart of linear-search proteins split into linear-only
and those with at least one accepted ReLink XL, by subunit count 1–6.

## References

[1] Graziadei, A. and Rappsilber, J. Structure 30, 37-54 (2022).
[2] Sinz, A. Angew. Chem. Int. Ed. 57, 6390-6396 (2018).
[3] Leitner, A. et al. Trends Biochem. Sci. 41, 20-32 (2016).
[4] Eagen, K. P. Trends Biochem. Sci. 43, 469-478 (2018).
[5] Matzinger, M. and Mechtler, K. J. Proteome Res. 20, 78-93 (2021).
