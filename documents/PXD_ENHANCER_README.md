# `pxd_enhancer` Module Reference

Reference for the Python package in [`src/pxd_enhancer/`](../src/pxd_enhancer). It describes what each
module does, the public entry points, which configuration the CLI actually reads, and how to call the
package from Python. For what the pipeline does end to end, read [ARCHITECTURE.md](ARCHITECTURE.md);
for command-line usage, read the [README](../README.md).

Verified against the code on 2026-12-01.

---

## 1. Modules

| Module | Main object | Purpose |
|---|---|---|
| `extractor.py` | `PXDMetadataEnhancer`, `select_relink_raws` | Orchestrates the 10 pipeline stages for one PXD |
| `pride_client.py` | `PrideClient` | PRIDE REST API v3: project details, file list, download links, publication info |
| `pmc_client.py` | `PMCClient` | PubMed Central: PMID→PMCID, BioC full text, supplementary files |
| `ncbi_client.py` | `NCBIClient` | NCBI Entrez: PubMed summaries and full text, DOI→PMID search. Needs an email |
| `data_store.py` | `DataStore` | Reads and writes the per-PXD cache directories under `store/` |
| `llm_client.py` | `LLMClient` | OpenAI-compatible chat client (OpenRouter or OpenAI) |
| `prompt_templates.py` | `PromptTemplates` | Loads the prompt text files from `prompts/` |
| `raw_processor.py` | `RawFileProcessor`, `is_complete_raw`, `pride_raw_size` | RAW download (aria2c or wget), size check, metadata extraction, mzML conversion, assessor |
| `assessor_runner.py` | `AssessorRunner` | Merges ThermoRawFileParser and mzML assessor outputs with PRIDE and publication data into the spectral summary |
| `ontology_mapper.py` | `OntologyMapper` | Maps instrument, fragmentation, organism, label, enzyme and modification names to ontology terms |
| `ols_client.py` | `lookup` | OLS4 fallback when the static maps in `ontology_mapper.py` have no match (cached per process) |
| `sdrf_writer.py` | `SDRFWriter` | Writes the crosslinking-template SDRF, one row per RAW file |
| `xi_config_generator.py` | `XiConfigGenerator` | Turns crosslinker definitions into xiSEARCH crosslinking and linear configs |
| `relink_runner.py` | `ReLinkRunner` | Prepares FASTA and filtered SDRF and runs ReLink once per taxid × crosslinker chemistry |
| `config.py` | `Config` | YAML configuration with defaults and dotted-key lookup |

`pxd_enhancer/__init__.py` exports `PXDMetadataEnhancer`, `NCBIClient`, `XiConfigGenerator`,
`RawFileProcessor`, `AssessorRunner`, `OntologyMapper`, `SDRFWriter` and `ReLinkRunner`. The other
modules are imported by path (for example `from pxd_enhancer.config import Config`).

Outside the package, `src/main.py` is the CLI. `src/ExtractMetadata.py` is a development test
script and `src/ExamingConfig.py` is a scratch script for inspecting Xi configs; neither is part of
the pipeline.

### Public entry points

| Class | Methods |
|---|---|
| `PXDMetadataEnhancer` | `process_pxd(pxd, ...)` (all 10 stages), `generate_sdrf(pxd)` (stages 6–7 from cached data only; the `--sdrf-only` flag), `get_pxd_metadata(pxd)`, `list_processed_pxds()` |
| `PrideClient` | `fetch_project_details`, `fetch_project_files`, `extract_file_download_links`, `extract_publication_info` |
| `PMCClient` | `pmid_to_pmcid`, `fetch_full_text`, `fetch_supplementary_files`, `download_supplementary_file`, `extract_text_sections` |
| `NCBIClient` | `fetch_pubmed_summary`, `pmid_to_pmcid`, `fetch_pubmed_full_text`, `search_pubmed`, `search_by_doi`, `fetch_publication_by_doi`, `get_publication_metadata` |
| `DataStore` | `get_pxd_dir`, `get_subdirs`, `get_work_dir`, `save_json`, `load_json`, `load_full_json`, `file_exists`, `list_pxds`, `compile_pxd_summary`, `save_pxd_summary` |
| `LLMClient` | `query`, `batch_query`, `parse_json_response`, `cache_response` |
| `PromptTemplates` | `get_prompt`, `get_prompts`, `list_prompts`, `reload_prompts`, `create_default_prompts` |
| `RawFileProcessor` | `select_files_for_assessment`, `run(file_list)` |
| `AssessorRunner` | `parse_per_file_metadata`, `parse_study_metadata`, `build_spectral_summary` |
| `OntologyMapper` | `map_instrument`, `map_dissociation`, `map_organism`, `map_label`, `map_cleavage_agent`, `map_modification` |
| `SDRFWriter` | `write(pxd, file_list, llm_responses, spectral_summary, pride_data, output_path, assessed_files)` |
| `XiConfigGenerator` | `get_crosslinker`, `get_dataset_crosslinker_names`, `safe_run_name`, `generate_configs`, `save_configs` |
| `ReLinkRunner` | `run_for_pxd`, `extract_taxids_from_sdrf`, `fetch_project_fasta`, `fetch_fasta_for_taxid`, `run_nextflow`, `write_filtered_sdrf` |

Behaviour worth knowing:

- **`DataStore` categories.** `save_json`/`load_json` accept the categories `pride`, `pmc`, `ncbi`,
  `llm`, `enhanced`, `assessment`, `sdrf` and `relink`; each is a subdirectory of `store/<PXD>/`
  that is created on first use. `configs/`, `search_results/`, `work/` and `af3_predictions/` are
  written by other components (see [STORE_LAYOUT.md](STORE_LAYOUT.md)). `compile_pxd_summary` /
  `save_pxd_summary` write `enhanced/summary.json`, which is separate from the
  `enhanced/metadata.json` that `process_pxd` writes.
- **`NCBIClient` and the DOI fallback.** `PXDMetadataEnhancer` creates an `NCBIClient` only when an
  email is available (the `NCBI_EMAIL` environment variable or an `email` argument). `main.py` does
  not pass an email, so on the command line the DOI-based publication lookup in stage 2 is active
  only when `NCBI_EMAIL` is set.
- **`ReLinkRunner` location.** `PXDMetadataEnhancer` builds `ReLinkRunner(relink_dir="./tools/relink")`,
  a path relative to the current directory, so run the CLI from the repository root.
- **LLM client.** `LLMClient` uses OpenRouter when `OPENROUTER_API_KEY` is set, otherwise OpenAI with
  `OPENAI_API_KEY`. The default temperature in the class is 0.3, and `PXDMetadataEnhancer` does not
  pass the `llm.temperature` value from the configuration file.
- **`process_pxd` defaults.** The Python default for `relink_profile` is `docker`; the CLI default
  (`--relink-profile`) is `singularity`.

---

## 2. Configuration

`Config` applies a YAML file over built-in defaults, but only when a path is passed and the file
exists: `main.py` does not look for `configs/config.yaml` on its own, so **always pass
`--config configs/config.yaml`**. Without it (or with a path that does not exist, which is silently
ignored) the built-in defaults run: base directory `./pxd_data`, model `gpt-4-turbo`, and a
different default prompt list. `main.py` reads only these keys:

| Key | Used for |
|---|---|
| `storage.base_dir` | The store root (`./store`) |
| `prompts.dir` | Prompt files (`./prompts`) |
| `prompts.enabled` | Prompts run by default (see below) |
| `llm.model` | Model name |
| `llm.base_url` | API base URL; `null` auto-detects OpenRouter vs OpenAI |
| `relink.work_dir` | Default for `--relink-work-dir` (Nextflow intermediates) |

Other keys (`llm.temperature`, `llm.max_retries`, `storage.cache_*`, `pride.*`, `pmc.*`, `ncbi.*`,
`download.*`, `assessment.*`, `sdrf.*`) exist in `Config.DEFAULT_CONFIG` but nothing in the CLI
reads them; behaviour is controlled by command-line flags instead. `python src/main.py --config configs/config.yaml --save-config <path>` writes the effective
configuration.
`configs/config_condensate_detection.yaml` is a separate configuration used only by
`scripts/test_condensate_detection.py`.

### Prompts

`configs/config.yaml` enables eight prompts: `disease_treatment`, `factor_values`, `ms_acquisition`,
`organism_sample`, `sample_attributes`, `sample_preparation`, `xlms_conditions`, `xlms_reagents`.
`prompts/condensate_detection.txt` exists but is not enabled. Select prompts per run with
`--prompts`. Each prompt file is plain text, and the model's JSON answers are cached in
`store/<PXD>/llm/responses.json`.

`--list-prompts` and `--create-prompts` read the `--prompts-dir` flag, not `prompts.dir` from the
YAML, so pass it explicitly: `python src/main.py --list-prompts --prompts-dir prompts`. Without
`--prompts-dir` they fail with a `TypeError` (the directory is `None`).

### Environment variables

| Variable | Use |
|---|---|
| `OPENROUTER_API_KEY` | LLM access through OpenRouter (preferred when set) |
| `OPENAI_API_KEY` | LLM access through OpenAI when OpenRouter is not configured |
| `NCBI_EMAIL` | Enables the NCBI DOI lookup (`NCBIClient` reads it; `PMCClient` does not) |
| `NCBI_API_KEY` | Optional; raises the NCBI rate limit |
| `XHAMLET_DOWNLOAD_BACKEND` | Default for `--download-backend` (`aria2c` or `wget`) |
| `XHAMLET_UNIPROT_FASTA_CACHE` | Overrides the UniProt FASTA cache directory (default `reference_data/uniprot_fasta/`) |
| `XHAMLET_DATABASE_URL` | PostgreSQL URL for `scripts/sync_result_database.py` |

---

## 3. Calling the package from Python

```python
import sys
sys.path.insert(0, "src")          # run from the repository root

from pxd_enhancer import PXDMetadataEnhancer

enhancer = PXDMetadataEnhancer(
    base_dir="./store",
    prompts_dir="./prompts",
    llm_model="google/gemma-4-31b-it",
)

result = enhancer.process_pxd(
    "PXD031997",
    no_download=True,      # metadata and LLM only; skip RAW download
    skip_xi=False,
)
print(result["stages"])    # {'pride': 'success', 'publication': ..., 'llm': ..., ...}

metadata = enhancer.get_pxd_metadata("PXD031997")   # enhanced/metadata.json
```

`process_pxd` returns a dictionary with a `stages` map (see the status values in
[ARCHITECTURE.md](ARCHITECTURE.md#2-per-pxd-pipeline-process_pxd)) plus stage outputs such as
`xi_config_paths` and, with `relink=True`, `relink` and `relink_input_coverage`.
Generate an SDRF from cached data without any network access:

```python
enhancer.generate_sdrf("PXD031997")
```

---

## 4. Logging and errors

`main.py` logs to the console and to `pxd_enhancer.log` (change with `--log-file`; `--verbose`
sets DEBUG and includes tracebacks). A PXD that raises is logged, counted as failed, and the
batch continues; the process exits with status 1 if any PXD failed. Stage failures that do not
raise are recorded in the `stages` map in `enhanced/metadata.json`.

## 5. Related documents

[ARCHITECTURE.md](ARCHITECTURE.md) (pipeline flow), [STORE_LAYOUT.md](STORE_LAYOUT.md) (output
directories), [XI_CONFIG_GENERATOR_SUMMARY.md](XI_CONFIG_GENERATOR_SUMMARY.md) (crosslinker
definitions), [OPERATIONS.md](OPERATIONS.md) (batch runs).
