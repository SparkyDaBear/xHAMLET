# Operations: Running, Monitoring and Publishing

How to run xHAMLET at scale on the Penn State ROAR Slurm cluster, check on batches, handle
failures, and move finished results into the database and website. For what each pipeline stage
does, see [ARCHITECTURE.md](ARCHITECTURE.md); for every command-line flag, see the
[README](../README.md).

Verified against the code, templates and scripts on 2026-12-01. Paths such as `/scratch/ims86/` and
`ncems_cr_default` are specific to this deployment.

---

## 1. Prerequisites

- The conda environment from `bash src/setup.sh` (Python 3.11, `aria2c`, ThermoRawFileParser, Java,
  Nextflow 25.04, Python dependencies); the Slurm scripts use `XHAMLET_ENV`
  (`/storage/work/ims86/.conda/envs/xhamlet` by default) and `CONDA_BASE`.
- `OPENROUTER_API_KEY` or `OPENAI_API_KEY` exported **before** `sbatch` (Slurm inherits the
  environment; keys are never written into job scripts). `NCBI_EMAIL` is optional and enables the
  DOI fallback for publications.
- The ReLink submodule checked out at the pinned commit (`tools/relink`).
- Run everything from the repository root; `ReLinkRunner` locates `tools/relink` relative to it.

---

## 2. One Slurm job per PXD

`src/job_scripts/gen_slurm_per_pxd.py` renders `assets/templates/xHAMLETfull.slurm` once per PXD.
The template runs the whole Python pipeline, including ReLink under Singularity, in one CPU
allocation: partition `basic`, account `ncems_cr_default`, 16 CPUs, **128 GB**, 7 days. It passes
`--force-taxid 9606`, `--relink`, `--relink-profile singularity`, `--relink-resume`,
`--relink-queue-size 1`, `--clean-mzml`, `--aria2c-connections 2`, `--nproc 1`, and a per-PXD Nextflow
work directory (`runs/<PXD>/work`).

```bash
python src/job_scripts/gen_slurm_per_pxd.py \
  assets/templates/xHAMLETfull.slurm \
  assets/crosslinking_datasets_confident_subset.csv \
  -o assets/slurm/<batch> \
  --count 50 --sort-by-raw-count \
  --exclude PXD003737 PXD006246
```

| Option | Effect |
|---|---|
| `pxd_csv` | A CSV with an `accession`, `PXD` or `PXDs` column, or a headerless first-column PXD list; all accessions in order if no selection flag is given |
| `--count N` | Require exactly `N` eligible PXDs |
| `--sort-by-raw-count` | Keep datasets with a positive RAW count, smallest first (ties by accession) |
| `--exclude PXD...` | Drop accessions |
| `--submit`, `--batch N`, `--dwell S` | Submit with `sbatch` in batches of `N`, pausing `S` seconds between batches |
| `--max-concurrent N` | Keep one job per PXD but chain them into `N` independent `afterany` dependency chains so only about `N` run at once; a failed job does not block the next job in its chain |

The generator rejects invalid or duplicate accessions, too few eligible datasets, and changed scripts
in an existing output directory. A batch directory contains:

- `PXD*.slurm`, one script per dataset;
- `selected_pxds.csv`, the selection in submission order;
- `submitted_jobs.csv`, the PXD → job ID map, written after every submission (a rerun skips
  recorded PXDs and stops on a submission error);
- `runs/<PXD>/slurm_<jobid>.log` and, when the script writes it, `pipeline.log` and `work/`.

`submitted_jobs.csv` records that Slurm accepted a job, not that the pipeline succeeded. To retry
failed jobs, use a new output directory or the retry array (section 4); the old directory remains as
an audit trail. Create the log directories before `sbatch`, or Slurm cannot open the log file.

Batches in the repository: `assets/slurm/pilot50*`, `next50`, `retry3`, `curated_tier1`,
`fasta_retry1`, `pride_fasta132`, `resource_retry1` and `remaining394/` (subfolders
`human_reviewed`, `pride_single`, `pride_multiple`, `hold_no_raw`; `hold_no_raw` currently holds no
scripts because those datasets list no `.raw` files in PRIDE). `remaining394/batch_manifest.csv`
records the groups and earlier job IDs. In `human_reviewed` jobs the taxid is forced to 9606 and
the script verifies the reviewed UniProt cache checksum before launch; `pride_single` and
`pride_multiple` keep the SDRF taxids and use the supplied FASTA, or the concatenation of all
supplied FASTAs.

---

## 3. Scratch workflow

The shared group store hit its disk quota during large runs, so 50 scripts in
`assets/slurm/remaining394/{human_reviewed,pride_multiple}` (43 and 7) do their heavy I/O on
`/scratch/ims86/xhamlet/<PXD>/` (override the root with `SCRATCH_ROOT`). The shared template does not
yet work this way.

1. Seed `scratch/<PXD>/store/<PXD>/` from `store/<PXD>/` with rsync, excluding `*.raw`, `*.RAW`,
   `*.mzML`, `*.mzml`, `*.aria2`, `work/` and (for seeding only) `results/`.
2. Run `src/main.py --data-dir scratch/<PXD>/store`, with `--relink-work-dir scratch/<PXD>/run/work`,
   `--log-file scratch/<PXD>/run/pipeline.log` and the Singularity image cache under `scratch/<PXD>/run`.
3. On exit (an `EXIT` trap, also on `scancel`), rsync the results back to `store/<PXD>/` with the
   same excludes, so **RAW, mzML and Nextflow work files are never copied to the group store**, and
   copy `pipeline.log` to the batch `runs/<PXD>/` directory.
4. If the python run and the copy both succeeded, delete `scratch/<PXD>/`; otherwise keep it for
   inspection or a `-resume`. Scratch is purged by the cluster policy, so do not rely on it for storage.

RAW files are downloaded into the scratch copy. After a successful run scratch is deleted, so a later
rerun downloads them again; after a failure the scratch copy, RAW files included, is kept and reused
by the next attempt.

---

## 4. Retry arrays

`scripts/build_relink_retry_array.py --batch-dir assets/slurm/remaining394` writes
`retry_array_manifest.tsv` (`pxd`, `script` columns) and `retry_array_manifest_skipped.tsv` (PXD and
reason). A PXD is included if it was submitted or cancelled (`cancelled_pending_20261118.csv`), is
not complete, is not queued or running, is not in `retry_exclusions.csv`, and its newest log does not
show an xiSEARCH `ArithmeticException: / by zero` (retrying cannot fix that).

A PXD counts as **complete** only when its newest `runs/<PXD>/slurm_*.log` contains
`Processing complete: N succeeded, 0 failed` and every taxid/chemistry group named in that log has a
non-empty `relink/taxid_*/<chem>/results/fdr/results.mzid`. A `results.mzid` by itself is not proof,
because one is written per group as the run progresses and files from earlier attempts are kept.

```bash
python scripts/build_relink_retry_array.py            # builds the manifest
sbatch --array=1-N%10 assets/slurm/remaining394/retry_array.slurm \
  assets/slurm/remaining394/retry_array_manifest.tsv
```

`N` is the manifest row count and `%10` limits the array to 10 concurrent tasks. Each task runs the
PXD's existing script and logs to `runs/<PXD>/slurm_<arrayjob>_<task>.log`. The wrapper accepts LF or
CRLF manifests. Array tasks download with **wget** (`XHAMLET_DOWNLOAD_BACKEND=wget`); export
`XHAMLET_DOWNLOAD_BACKEND=aria2c` before `sbatch` to use aria2c. Do not rebuild the manifest while an
array is running: array tasks are not matched to PXDs by job name, so running PXDs would look idle.
Custom manifests (such as `retry_array_manifest_dl50_rerun47.tsv`) are plain `pxd<TAB>script` files.

---

## 5. Downloads

RAW files come from the PRIDE FTP links, rewritten to HTTPS, into `store/<PXD>/work/` (or the scratch
copy) and are reused by later runs. A file is complete when its size equals PRIDE's `fileSizeBytes` and
no `.aria2` marker exists.

| Setting | Value |
|---|---|
| Backend | `--download-backend aria2c` (default, `--aria2c-connections` per file) or `wget` (one connection, writes `<file>.part` and renames on success) |
| Attempts | 6 per file, exponential backoff starting at 30 s and capped at 10 min, with jitter |
| Retried | aria2c exit codes 1, 2, 5, 6, 7, 19, 22 and 29; wget exit 4 and HTTP 429/5xx |
| Per-attempt timeout | 20 min for aria2c, 2 h for wget |
| Cooldown | After 3 consecutive failed files, wait 10 min and continue; abort the download phase after 3 cooldowns without a success; failed files get one more pass after a final cooldown |

An aria2c partial cannot be resumed by wget and is discarded; interrupted `.aria2` downloads under
aria2c resume. Files that still fail are skipped by ReLink (the run is `partial`) rather than stopping
it, as long as at least one verified RAW remains.

---

## 6. ReLink runtime

- **Resources under Slurm.** If `SLURM_JOB_ID` is set, `assets/relink_slurm_resources.config` is added:
  tasks run locally inside the allocation, one at a time, using the allocated CPUs and 85% of the
  allocated memory; xiSEARCH's Java heap is 80% of its task memory. No nested Slurm jobs are
  submitted. With the `conda` profile `assets/relink_local_resources.config` is used instead (32 CPUs,
  64 GB cap for xiSEARCH). The `js2-m3-medium` (8 CPUs, 24 GB) and `js2-m3-xl` (xiSEARCH 96 GB with an
  80 GB heap; recalibration 96 GB; xiFDR 64 GB) profiles run through Docker with fixed limits.
- **Container image.** With the `singularity` profile, `assets/nextflow_singularity_docker_pull.config`
  uses the installed ReLink image `tools/relink/work/singularity/ghcr.io-bigbio-relink-1.0.0.img` when
  readable, so a private image cache does not trigger another registry pull. Set
  `XHAMLET_RELINK_IMAGE` to an absolute path to use another image; a path that is not a readable file
  makes configuration fail. Other module images are pulled through `docker://` URIs.
- **Nextflow state.** Each group runs from its own `results/.nextflow-run/` directory so concurrent
  PXDs do not share history or lock files. The scripts keep a per-run image cache seeded with links to
  the shared images in `/storage/group/epo2/default/ims86/.singularity`, because concurrent image
  promotion is not safe. Live output goes to `results/.nextflow-run/<run>.stdout.log`.
- **Resuming and cleanup.** `--relink-resume` passes `-resume` to Nextflow. After every group, whether
  it succeeded or failed, the runner executes `nextflow clean <run> -f` in the group's launch directory.
- **Time limit.** ReLink's long processes have a limit of 20 h multiplied by the attempt number
  (`tools/relink/conf/base.config`); a search that exceeds it fails regardless of `--mem`.

---

## 7. Checking status

```bash
squeue -u $USER                                  # what is queued or running
sacct -j <jobid> --format=JobID,State,Elapsed,MaxRSS,ReqMem
tail -n 40 assets/slurm/<batch>/runs/<PXD>/slurm_<jobid>.log
```

The last pipeline line for a good run is `Processing complete: N succeeded, 0 failed`, and `main.py`
exits 1 if the PXD failed. A `partial` ReLink exits 0, so a `COMPLETED` job is not necessarily a
complete search. Use the completeness rule from section 4 (log line plus a non-empty
`fdr/results.mzid` per group) and the `stages` map in `enhanced/metadata.json` (`relink` is
`success`, `partial` or `failed`; `partial` lists the skipped RAW files in `relink_input_coverage`).

### Common failures

| Symptom in the log | Cause | Action |
|---|---|---|
| `Unsupported crosslinker` / `lacks verified XiSearch chemistry` | Name not in, or `NeedsVerification` in, `assets/crosslinker_definitions.json` | Add or verify the entry ([XI_CONFIG_GENERATOR_SUMMARY.md](XI_CONFIG_GENERATOR_SUMMARY.md)) |
| `No PRIDE-size-verified RAW files found` | No complete RAW in `work/` | Check downloads (section 5); archive-extracted RAWs are never eligible |
| `PRIDE FASTA ... is not a FASTA file` | A PRIDE `.fasta`/`.fa`/`.fas` file does not start with `>` (for example PXD049300) | Needs a code fix or a corrected local FASTA |
| `Process exceeded running time limit (20h)` | xiSEARCH search too slow or stalled | Not fixed by more memory; see the time-limit note above |
| `ArithmeticException: / by zero` (xiSEARCH, exit 255) | Unexplained xiSEARCH crash on some datasets | The retry builder skips these |
| xiFDR `NullPointerException` | No crosslinks passed FDR (seen for PXD065870, PXD065871 and PXD065961) | Not retryable; open item |
| Log or file writes failing with disk-quota errors | Group store at its limit | Use the scratch workflow (section 3) |
| HTTP 403 / timeouts from PRIDE | Transient PRIDE API or FTP problems | Retry later; author FASTAs can be fetched with `wget` into `store/<PXD>/relink/fasta/` |

A running catalogue of failures with tracebacks is kept in `logs/failures.log`; it is a local file
(`*.log` is git-ignored) and is not in the repository. A 2026-10-14 analysis of crosslinker extraction
is in [analysis/CROSSLINKER_EXTRACTION_FAILURE_ANALYSIS.md](analysis/CROSSLINKER_EXTRACTION_FAILURE_ANALYSIS.md).

---

## 8. After the runs finish: results, database, website

Order matters. Each step reads the previous one's output.

1. **Search exports.** The pipeline runs `scripts/export_search_results.py` after ReLink. To backfill:
   `python scripts/export_search_results.py --all --completed-pxd-file /tmp/exported_pxds.txt`.
2. **Catalog sync.**
   `python scripts/sync_result_database.py --pxd-file /tmp/exported_pxds.txt` (add `--force` to replace
   an unchanged entry). It hashes every file under each PXD, including multi-GB mzIdentML files, so
   large PXDs take a long time; run it detached and back up `xhamlet-results.sqlite3` first. It
   refreshes the PPI index when it finishes.
3. **Reference data** (once, or after a release change): `python scripts/sync_reference_ppis.py`.
4. **Website snapshot.** `python scripts/sync_result_database.py --snapshot-only --static-snap` with
   **no** `--pxd` selection. A snapshot written together with `--pxd` contains only those PXDs.
5. **Linear search pages.** `python scripts/export_linear_website.py`. It reads every
   `store/PXD*/search_results/linear.csv`, skips and reports projects that fail its checks (keeping
   their previous entries), and exits 1 if any were skipped; `--strict` aborts on the first failure.
6. **Publish.** Commit the snapshot (`web/results-explorer/data/catalog.json`) and the linear index and
   chunks. **Pushing to `main` deploys the website** through GitHub Pages
   (`.github/workflows/deploy-results-explorer.yml`).

AF3 inputs for completed PXDs: `python scripts/prepare_af3_ppi_jobs.py --pxd-file done.txt` (writes
files only), then submit the commands you choose and promote the results
(`scripts/promote_af3_predictions.py`); see the README for the options.

### UniProt FASTA cache

Proteomes used for the searches are cached in `reference_data/uniprot_fasta/taxid_<id>_reviewed.fasta`
with a `.json` file (query, size, sequence count, SHA-256). The cache never expires. To refresh a taxid
after a UniProt release, delete its two files; the next run downloads it again. Concurrent jobs take a
file lock so only one downloads, and a download that breaks mid-stream is restarted.

### Known stale items

- `src/job_scripts/check_run.py` is a copy from the HAMLET project (it imports `hamlet_version` from a
  directory that does not exist here) and does not run.
- Per-PXD LLM file assignments (`llm/file_assignments*.json`) are legacy artifacts and unused.
