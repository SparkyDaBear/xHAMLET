# Crosslinker Definitions and Xi Config Generation

How xHAMLET turns the crosslinker (and related sample-preparation details) the LLM extracts into
xiSEARCH configuration files, and how to add a new crosslinker. This covers pipeline stage 8
(see [ARCHITECTURE.md](ARCHITECTURE.md)); the code is
[`src/pxd_enhancer/xi_config_generator.py`](../src/pxd_enhancer/xi_config_generator.py).

Verified against the code and `assets/` on 2026-12-01.

---

## 1. Inputs

| File | Role |
|---|---|
| `assets/crosslinker_definitions.json` | The crosslinker registry (section 2) |
| `assets/quencher_definitions.json` | Quenching reagents and the mono-link masses they give with specific crosslinkers (section 4) |
| `store/<PXD>/llm/responses.json` | The LLM answers; three keys are used: `comment[cross-linker]`, `comment[quenching reagent]`, `comment[cleavage agent details]` |
| `assets/example_xi_configs/` | Reference `xi_crosslinking.conf` and `xi_linear.conf`; not read by the code |

`XiConfigGenerator` is constructed without arguments and loads both JSON files from `assets/`.

---

## 2. The crosslinker registry

`assets/crosslinker_definitions.json` has the top-level keys `crosslinkers` (a list; 156 entries at
the time of writing), `validation_info`, `notes` and `_xlmod_audit`. The counts in
`validation_info` (`total_validated`, `total_extended`) are out of date; count the list instead.

Each entry has these fields:

| Field | Meaning |
|---|---|
| `name`, `short_name` | Identifiers; `short_name` is the name written into the Xi config |
| `full_name`, `type`, `notes` | Descriptive |
| `aliases` | Other spellings that should resolve to this entry |
| `xi_class` | How the line is written in the Xi config (section 3) |
| `mass` | Crosslinker mass in Da |
| `linked_aminoacids` | Residues for symmetric crosslinkers |
| `first_linked_aminoacids`, `second_linked_aminoacids` | Residues for asymmetric crosslinkers; `*` means any residue, `nterm` the protein N-terminus |
| `stubs` | Cleavage stub masses for MS-cleavable reagents, or `null` |
| `ms_cleavable` | Boolean or `null` |
| `search_variants` | Optional list of alternative mass/residue pairs searched as separate crosslinker lines (two entries use it) |
| `xisearch_validated` | `true` only when the reagent is defined in xiSEARCH's own `BasicConfigEntries.conf` (8 entries) |
| `xlmod_accession` | XLMOD ontology accession, or `null` |
| `sdrf_comment_cross_linker` | Pre-built SDRF value such as `NT=SDA;AC=XLMOD:02134` (some entries) |

A reagent must appear here under its `name`, `short_name` or an alias, or the pipeline cannot use it.

**Name matching** (`get_crosslinker`) is a case-insensitive exact lookup against name, short name
and aliases. If that fails and the string ends with a parenthesised abbreviation, for example
`Bis(sulfosuccinimidyl)suberate (BS3)`, the abbreviation is tried. There is no fuzzy matching.
Placeholder values (`null`, `none`, empty) are ignored.

---

## 3. `xi_class` values and the Xi line they produce

| `xi_class` | Entries | Line written to the config |
|---|---|---|
| `SymetricSingleAminoAcidRestrictedCrossLinker` | 37 | `crosslinker:<class>:Name:<short_name>;MASS:<mass>;LINKEDAMINOACIDS:<residues>[;STUBS:<stubs>]` |
| `AsymetricSingleAminoAcidRestrictedCrossLinker` | 46 | `crosslinker:<class>:Name:<short_name>;MASS:<mass>;FIRSTLINKEDAMINOACIDS:<a>;SECONDLINKEDAMINOACIDS:<b>[;STUBS:<stubs>]`, or one such line per `search_variants` item |
| `NonCovalentBound` | 7 | `crosslinker:NonCovalentBound:Name:<short_name>` (no mass or residues) |
| `LinearCrosslinker` | 1 | `crosslinker:LinearCrosslinker:NAME:linear` |
| `NeedsVerification` | 65 | **Refused.** Config generation raises an error |

(The spelling `Symetric` / `Asymetric` is xiSEARCH's class name.)

`NeedsVerification` is deliberate: the reagent is known by name, but nobody has confirmed its
mass and linked residues. Stage 8 then reports that reagent as failed rather than guessing. There is
no fallback to DSSO: an unknown name, or no crosslinker named at all, also raises an error.

---

## 4. What a generated config contains

Both configs are built from one template in `xi_config_generator.py`, so everything except the
items below is identical for every dataset (10 ppm precursor and 20 ppm fragment tolerance,
carbamidomethyl-C fixed, B/Y/peptide ions, losses, one missed cleavage, minimum peptide length 6,
and so on).

| Section | Crosslinking config | Linear config |
|---|---|---|
| Crosslinker | The reagent's line(s) from section 3 | `crosslinker:LinearCrosslinker:NAME:linear` |
| Variable modifications | Methionine oxidation, plus the quencher mono-link modifications if the quencher is known and defined for this crosslinker | Methionine oxidation only |
| Digestion | From `comment[cleavage agent details]` | Same |
| `TOPMATCHESONLY` | `true` | `false` |

**Digestion.** Enzyme names are matched by substring: *tryp*, *lys*, *peps*, *chym*, *glu*, *asp*
map to trypsin (K,R), Lys-C (K), pepsin (F,L,W), chymotrypsin (F,L,W,Y), Glu-C (D,E) and Asp-N (D),
each with proline as a constraining residue. If no enzyme is parsed, the default is trypsin plus
Lys-C.

**Quencher.** The LLM value is normalised (lower-cased, concentration and pH removed, first
comma-separated item) and looked up in `quencher_definitions.json`. Ten quenchers are defined
(Tris, ammonium bicarbonate, ammonia, glycine, lysine, ethanolamine, hydroxylamine,
2-mercaptoethanol, cysteine, DTT); each lists, per crosslinker short name, a modification symbol,
mass and target residues. A quencher or quencher/crosslinker pair that is not defined logs a warning
and adds no modification.

---

## 5. Where it runs and what it writes

`extractor.py` stage 8 calls `get_dataset_crosslinker_names` to list every distinct reagent in the
dataset's `comment[cross-linker]` answer.

- One name: `generate_configs` then `save_configs` write `store/<PXD>/configs/xi_crosslinking.conf`
  and `xi_linear.conf`.
- Several names: one independent pair per reagent, `xi_crosslinking_<chem>.conf` and
  `xi_linear_<chem>.conf`, where `<chem>` is `safe_run_name(name)` (lower-case, non-alphanumerics
  replaced by `_`). A reagent that cannot be configured is skipped with a warning; the stage fails
  only if none succeeds. Reagents are never combined into one search.

The result dictionary keeps `xi_config_paths` (the first pair) and `xi_config_paths_by_crosslinker`.
ReLink (stage 9) resolves the reagents again and runs one search per taxid × chemistry with the
matching pair.

---

## 6. Adding or fixing a crosslinker

1. **Check why it failed.** A `Skipping unsupported crosslinker chemistries` warning means the name
   or alias is not in the registry; an error mentioning `lacks verified XiSearch chemistry` means the
   entry exists with `xi_class: NeedsVerification`.
2. **Find the chemistry in a primary source.** You need the monoisotopic mass added by the
   crosslinker to the two linked peptides, which residues each end reacts with, and whether it is
   MS-cleavable. Record the source in `notes`.
3. **Edit the entry in `assets/crosslinker_definitions.json`.** Choose the `xi_class` from section 3,
   fill `mass`, the linked-residue fields (`first_/second_linked_aminoacids` for asymmetric reagents),
   `stubs`, `ms_cleavable`, add every spelling seen in papers to `aliases`, and the XLMOD accession if
   one exists. Leave `xisearch_validated` as `false` unless xiSEARCH ships the definition.
4. **Regenerate the configs** by re-running the PXD. Stage 8 always rewrites the config files, and
   cached PRIDE, publication and LLM results are reused unless `--force-refresh` is given. To check a
   definition without running the pipeline, call `XiConfigGenerator().generate_configs(pxd,
   llm_responses, crosslinker_name=...)` on the `data` object in `llm/responses.json`.
5. **Check the generated config** under `store/<PXD>/configs/` and run a search before trusting the
   result.

**Worked example, `sulfo-SBP` (PXD004920).** The dataset names two reagents, `sulfo-SDA` and
`sulfo-SBP`, so stage 8 writes two config pairs. The `sulfo-SBP` entry had been drafted as `NeedsVerification` with
no mass. It now reads: `xi_class: AsymetricSingleAminoAcidRestrictedCrossLinker`, `mass: 208.05243`,
`first_linked_aminoacids: "*"` (the benzophenone inserts into C-H bonds), `second_linked_aminoacids:
"K,S,Y,T,nterm"` (the sulfo-NHS ester), `ms_cleavable: false`, with aliases `SBP` and `BENZO`
(source: PMID 28430416, recorded in `notes`). The SDA entry is the same layout, with mass
82.04186484, and is a good template for other photo-crosslinkers. `sulfo-SBP` is still
`xisearch_validated: false` and has not yet been run through xiSEARCH, so check its first results. The generator now produces
`crosslinker:AsymetricSingleAminoAcidRestrictedCrossLinker:Name:sulfo-SBP;MASS:208.05243;FIRSTLINKEDAMINOACIDS:*;SECONDLINKEDAMINOACIDS:K,S,Y,T,nterm`
for it (checked directly; the `xi_*_sulfo_sbp.conf` files appear in the store once the PXD is
re-run).

### Helper script

`scripts/normalize_crosslinker_database.py` scans the cached `comment[cross-linker]` answers in
`store/*/llm/responses.json`, maps spellings to existing entries (adding aliases), and writes drafts
for genuinely new reagents to `assets/crosslinker_definitions.pending.json`. Drafts are never merged
automatically because a mass must be verified by a person. Its decisions are cached in
`assets/crosslinker_normalization_cache.json`.

---

## 7. Related documents

[ARCHITECTURE.md](ARCHITECTURE.md) (stages 8 and 9), [PXD_ENHANCER_README.md](PXD_ENHANCER_README.md)
(module reference), [OPERATIONS.md](OPERATIONS.md) (failure triage).
