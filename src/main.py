#!/usr/bin/env python3
"""
CLI for PXD Metadata Enhancer
Orchestrates downloading and enriching PRIDE project metadata with LLM-extracted information
"""

import argparse
import logging
import os
import sys
from typing import List, Optional
from pathlib import Path
import pandas as pd

from pxd_enhancer import PXDMetadataEnhancer
from pxd_enhancer.config import Config
from pxd_enhancer.prompt_templates import PromptTemplates


def setup_logging(level: str = "INFO", log_file: str = "pxd_enhancer.log") -> None:
    """Setup logging configuration"""
    log_format = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    handlers = [logging.StreamHandler(sys.stdout)]
    if log_file:
        import os
        os.makedirs(os.path.dirname(log_file), exist_ok=True) if os.path.dirname(log_file) else None
        handlers.append(logging.FileHandler(log_file))
    logging.basicConfig(
        level=getattr(logging, level.upper()),
        format=log_format,
        handlers=handlers,
    )


def create_parser() -> argparse.ArgumentParser:
    """Create argument parser"""
    parser = argparse.ArgumentParser(
        description="Enhance PRIDE project metadata with LLM-extracted information",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Process a single PXD
  python main.py --pxd PXD000001
  
  # Process multiple PXDs
  python main.py --pxd PXD000001 PXD000002 PXD000003
  
  # Process with custom configuration
    python main.py --pxd PXD000001 --config configs/config.yaml
  
  # Force refresh cached data
  python main.py --pxd PXD000001 --force-refresh
  
  # Use specific prompts only
  python main.py --pxd PXD000001 --prompts organism disease
  
  # Create default prompts
  python main.py --create-prompts
        """
    )
    
    parser.add_argument(
        "--pxd",
        nargs="+",
        help="PXD accession(s) to process (e.g., PXD000001 PXD000002)"
    )
    
    parser.add_argument(
        "--config",
        default=None,
        help="Path to configuration YAML file"
    )
    
    parser.add_argument(
        "--data-dir",
        default=None,
        help="Base directory for storing data (overrides config storage.base_dir)"
    )
    
    parser.add_argument(
        "--prompts-dir",
        default=None,
        help="Directory containing prompt files (overrides config prompts.dir)"
    )
    
    parser.add_argument(
        "--prompts",
        nargs="+",
        default=None,
        help="Specific prompts to use (e.g., organism disease)"
    )
    
    parser.add_argument(
        "--model",
        default=None,
        help="LLM model to use (overrides config llm.model)"
    )

    parser.add_argument(
        "--llm-base-url",
        default=None,
        metavar="URL",
        help="LLM API base URL (overrides config llm.base_url). Auto-detects OpenRouter vs OpenAI from environment when unset."
    )
    
    parser.add_argument(
        "--force-refresh",
        action="store_true",
        help="Reprocess even if cached data exists"
    )

    parser.add_argument(
        "--pxd-file",
        default=None,
        metavar="TSV",
        help="TSV file with an 'Accession' column listing PXD IDs to process"
    )

    parser.add_argument(
        "--no-download",
        action="store_true",
        help="Skip raw file download, thermorawfileparser, and mzML_assessor (Stages 3-4)"
    )

    parser.add_argument(
        "--skip-spectral",
        action="store_true",
        help="Skip mzML conversion and mzML_assessor (download + metadata JSON still run)"
    )

    parser.add_argument(
        "--clean-raw",
        action="store_true",
        help="Delete each .raw file immediately after thermorawfileparser completes"
    )

    parser.add_argument(
        "--clean-mzml",
        action="store_true",
        help="Delete .mzML files from work/ after mzML_assessor completes"
    )

    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        metavar="N",
        help="Process only the first N raw files per PXD (useful for testing)"
    )

    parser.add_argument(
        "--aria2c-connections",
        type=int,
        default=16,
        metavar="N",
        help="aria2c connections per file (--max-connection-per-server, default: 16)"
    )

    parser.add_argument(
        "--download-backend",
        choices=["aria2c", "wget"],
        default=os.environ.get("XHAMLET_DOWNLOAD_BACKEND", "aria2c"),
        help="Tool used to download RAW files (default: $XHAMLET_DOWNLOAD_BACKEND or "
             "aria2c). wget uses one connection per file and ignores --aria2c-connections."
    )

    parser.add_argument(
        "--nproc",
        default="1",
        metavar="N|auto",
        help=(
            "Number of parallel workers for Phase 1 raw file processing "
            "(download + thermorawfileparser) within each PXD job. "
            "Use 'auto' to set floor(cpu_count / num_pxds), minimum 1. "
            "Default: 1 (serial)."
        ),
    )

    parser.add_argument(
        "--skip-sdrf",
        action="store_true",
        help="Skip SDRF TSV generation (Stage 6)"
    )

    parser.add_argument(
        "--skip-xi",
        action="store_true",
        help="Skip Xi search engine config generation (Stage 8)"
    )

    parser.add_argument(
        "--relink",
        action="store_true",
        help="Run ReLink quantification stage (Stage 9, opt-in)"
    )

    parser.add_argument(
        "--relink-profile",
        default="singularity",
        help="Nextflow profile for ReLink stage (default: singularity)"
    )

    parser.add_argument(
        "--relink-resume",
        action="store_true",
        help="Pass -resume to Nextflow when running ReLink"
    )

    parser.add_argument(
        "--relink-work-dir",
        default=None,
        metavar="DIR",
        help="Nextflow work directory for ReLink (-work-dir). Overrides NXF_WORK."
    )

    parser.add_argument(
        "--relink-queue-size",
        type=int,
        default=None,
        metavar="N",
        help="Max concurrent Nextflow tasks for ReLink (-qs). Default: Nextflow default."
    )

    parser.add_argument(
        "--force-taxid",
        default=None,
        metavar="TAXID",
        help=(
            "Run ReLink for this single NCBITaxon ID (e.g. 9606) instead of the "
            "organisms in the SDRF. A PRIDE-supplied FASTA is still used when present; "
            "the taxid then only names the run directory, and otherwise selects the "
            "UniProt FASTA. Default: use SDRF organisms."
        )
    )

    parser.add_argument(
        "--sdrf-only",
        action="store_true",
        help=(
            "Generate the SDRF TSV (and validate it) from cached data only. "
            "Does not run any download, LLM, or Xi config stages. "
            "Useful for projects processed before Stage 6 was added."
        )
    )

    parser.add_argument(
        "--create-prompts",
        action="store_true",
        help="Create default prompt files and exit"
    )
    
    parser.add_argument(
        "--list-prompts",
        action="store_true",
        help="List available prompts and exit"
    )
    
    parser.add_argument(
        "--save-config",
        default=None,
        help="Save current configuration to YAML file and exit"
    )
    
    parser.add_argument(
        "--log-file",
        default="pxd_enhancer.log",
        metavar="FILE",
        help="Log file path (default: pxd_enhancer.log). Use '' to disable file logging."
    )

    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable verbose logging"
    )
    
    return parser


def load_pxd_file(path: str) -> List[str]:
    """
    Load PXD accession IDs from a TSV file.

    The file must have an 'Accession' column (case-insensitive).  Other columns
    are ignored.  Blank rows and comment lines starting with '#' are skipped.

    Args:
        path: Path to the TSV file.

    Returns:
        List of unique PXD accession strings.
    """
    df = pd.read_csv(path, sep="\t", comment="#")
    # Case-insensitive column lookup
    col_map = {c.lower(): c for c in df.columns}
    if "accession" not in col_map:
        raise ValueError(
            f"TSV file '{path}' has no 'Accession' column. "
            f"Found: {list(df.columns)}"
        )
    accession_col = col_map["accession"]
    pxds = df[accession_col].dropna().astype(str).str.strip()
    pxds = pxds[pxds.str.startswith("PXD")]
    return pxds.unique().tolist()


def main():
    """Main CLI entry point"""
    parser = create_parser()
    args = parser.parse_args()
    if args.force_taxid is not None and not args.force_taxid.strip().isdigit():
        parser.error("--force-taxid must be a numeric NCBITaxon ID (e.g. 9606)")

    # Setup logging
    log_level = "DEBUG" if args.verbose else "INFO"
    setup_logging(log_level, log_file=args.log_file or "")
    logger = logging.getLogger(__name__)

    logger.info("=" * 80)
    logger.info("PXD Metadata Enhancer")
    logger.info("=" * 80)

    # Load configuration
    config = Config(args.config)
    if args.relink_work_dir is None:
        args.relink_work_dir = config.get("relink.work_dir")

    # Override with CLI args
    if args.data_dir is not None:
        config.config["storage"]["base_dir"] = args.data_dir
    if args.prompts_dir is not None:
        config.config["prompts"]["dir"] = args.prompts_dir
    if args.model is not None:
        config.config["llm"]["model"] = args.model
    if args.llm_base_url is not None:
        config.config["llm"]["base_url"] = args.llm_base_url

    # Handle special commands
    if args.create_prompts:
        logger.info("Creating default prompts in %s", args.prompts_dir)
        PromptTemplates.create_default_prompts(args.prompts_dir)
        logger.info("Done!")
        return

    if args.list_prompts:
        prompts = PromptTemplates(args.prompts_dir)
        logger.info("Available prompts:")
        for prompt in prompts.list_prompts():
            logger.info("  - %s", prompt)
        return

    if args.save_config:
        logger.info("Saving configuration to %s", args.save_config)
        config.save_yaml(args.save_config)
        logger.info("Done!")
        return

    # Assemble PXD list from --pxd and/or --pxd-file
    pxds: List[str] = []
    if args.pxd:
        pxds.extend(args.pxd)
    if args.pxd_file:
        try:
            file_pxds = load_pxd_file(args.pxd_file)
            logger.info("Loaded %d PXD(s) from %s", len(file_pxds), args.pxd_file)
            pxds.extend(file_pxds)
        except Exception as exc:
            logger.error("Failed to load PXD file '%s': %s", args.pxd_file, exc)
            sys.exit(1)

    # Deduplicate while preserving order
    seen: set = set()
    pxds = [p for p in pxds if not (p in seen or seen.add(p))]

    if not pxds:
        parser.print_help()
        logger.error("No PXDs specified. Use --pxd or --pxd-file.")
        sys.exit(1)

    # Resolve --nproc
    import os as _os
    nproc_str = str(args.nproc).strip().lower()
    if nproc_str == "auto":
        cpu_count = _os.cpu_count() or 1
        nproc = max(1, cpu_count // max(len(pxds), 1))
        logger.info("--nproc auto → %d workers (cpu_count=%d, pxds=%d)", nproc, cpu_count, len(pxds))
    else:
        try:
            nproc = max(1, int(nproc_str))
        except ValueError:
            logger.error("--nproc must be a positive integer or 'auto', got: %s", args.nproc)
            sys.exit(1)

    configured_prompts = config.get("prompts.enabled", None)
    if configured_prompts is not None and not isinstance(configured_prompts, list):
        logger.warning(
            "Ignoring prompts.enabled from config because it is not a list: %r",
            configured_prompts,
        )
        configured_prompts = None

    if args.relink and args.relink_work_dir:
        relink_work_path = Path(args.relink_work_dir).expanduser().resolve()
        try:
            relink_work_path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            logger.error(
                "Cannot create ReLink work directory '%s': %s",
                relink_work_path,
                exc,
            )
            sys.exit(1)
        if not os.access(relink_work_path, os.W_OK | os.X_OK):
            logger.error("ReLink work directory is not writable: %s", relink_work_path)
            sys.exit(1)
        args.relink_work_dir = str(relink_work_path)

    # Print batch plan
    logger.info("-" * 80)
    logger.info("Batch plan:")
    logger.info("  PXDs to process  : %d", len(pxds))
    logger.info("  Data directory   : %s", config.get("storage.base_dir"))
    logger.info("  LLM model        : %s", config.get("llm.model"))
    if args.prompts:
        logger.info("  Prompt selection : CLI --prompts (%d)", len(args.prompts))
    elif configured_prompts:
        logger.info("  Prompt selection : config prompts.enabled (%d)", len(configured_prompts))
    else:
        logger.info("  Prompt selection : all prompt files in prompts dir")
    if args.sdrf_only:
        logger.info("  Mode             : SDRF-only (generate from cached data)")
    else:
        logger.info("  No download      : %s", args.no_download)
        logger.info("  Skip spectral    : %s", args.skip_spectral)
        logger.info("  Clean .raw       : %s", args.clean_raw)
        logger.info("  Clean .mzML      : %s", args.clean_mzml)
        logger.info("  File limit       : %s", args.limit or "unlimited")
        logger.info("  Download backend : %s", args.download_backend)
        logger.info("  aria2c conns     : %d", args.aria2c_connections)
        logger.info("  nproc            : %d", nproc)
        logger.info("  Skip SDRF        : %s", args.skip_sdrf)
        logger.info("  Skip Xi          : %s", args.skip_xi)
        logger.info("  Run ReLink       : %s", args.relink)
        logger.info("  ReLink profile   : %s", args.relink_profile)
        logger.info("  ReLink resume    : %s", args.relink_resume)
        logger.info("  ReLink work dir  : %s", args.relink_work_dir or "(default)")
        logger.info("  ReLink queue size: %s", args.relink_queue_size or "(default)")
        logger.info("  Forced taxid     : %s", args.force_taxid or "(from SDRF)")
    logger.info("-" * 80)

    # Create enhancer
    try:
        logger.info("Initializing PXDMetadataEnhancer...")
        enhancer = PXDMetadataEnhancer(
            base_dir=config.get("storage.base_dir"),
            prompts_dir=config.get("prompts.dir"),
            llm_model=config.get("llm.model"),
            llm_base_url=config.get("llm.base_url"),
        )
        logger.info("Initialization successful!")
    except Exception as e:
        logger.error("Failed to initialize: %s", e, exc_info=True)
        sys.exit(1)

    # Process PXDs
    succeeded = []
    failed = []

    for pxd in pxds:
        try:
            if args.sdrf_only:
                result = enhancer.generate_sdrf(pxd)
            else:
                prompt_keys = args.prompts if args.prompts else configured_prompts
                result = enhancer.process_pxd(
                    pxd,
                    force_refresh=args.force_refresh,
                    prompt_keys=prompt_keys,
                    no_download=args.no_download,
                    skip_spectral=args.skip_spectral,
                    clean_raw=args.clean_raw,
                    clean_mzml=args.clean_mzml,
                    limit=args.limit,
                    aria2c_connections=args.aria2c_connections,
                    download_backend=args.download_backend,
                    nproc=nproc,
                    skip_sdrf=args.skip_sdrf,
                    skip_xi=args.skip_xi,
                    relink=args.relink,
                    relink_profile=args.relink_profile,
                    relink_resume=args.relink_resume,
                    relink_work_dir=args.relink_work_dir,
                    relink_queue_size=args.relink_queue_size,
                    force_taxid=args.force_taxid,
                )
            stages = result.get("stages", {})
            if args.relink and stages.get("relink") == "failed":
                failed.append(pxd)
                logger.error("✗ %s — ReLink stage failed; stages: %s", pxd, stages)
                continue
            succeeded.append(pxd)
            if args.relink and stages.get("relink") == "partial":
                logger.warning("%s — ReLink completed with partial RAW input; stages: %s", pxd, stages)
            else:
                logger.info("✓ %s — stages: %s", pxd, stages)

        except Exception as e:
            failed.append(pxd)
            logger.error("✗ %s failed: %s", pxd, e, exc_info=args.verbose)
            continue

    logger.info("=" * 80)
    logger.info(
        "Processing complete: %d succeeded, %d failed",
        len(succeeded), len(failed),
    )
    if failed:
        logger.warning("Failed PXDs: %s", ", ".join(failed))
    logger.info("Data saved to: %s", config.get("storage.base_dir"))
    logger.info("=" * 80)
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
