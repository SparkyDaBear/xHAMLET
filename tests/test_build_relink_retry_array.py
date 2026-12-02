import csv
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_relink_retry_array as builder


class RetryArrayManifestTests(unittest.TestCase):
    def test_manifest_writer_uses_unix_line_endings(self):
        with TemporaryDirectory() as temp:
            batch = Path(temp) / "batch"
            cohort = batch / "cohort"
            cohort.mkdir(parents=True)
            script = cohort / "PXD1.slurm"
            script.write_text("#!/bin/bash\n")
            (cohort / "submitted_jobs.csv").write_text(f"pxd,script\nPXD1,{script}\n")
            output = batch / "manifest.tsv"
            with patch.object(sys, "argv", [
                "build_relink_retry_array.py", "--batch-dir", str(batch),
                "--store", str(Path(temp) / "store"), "--output", str(output),
            ]), patch.object(builder, "active_job_names", return_value=set()):
                builder.main()

            self.assertEqual(
                output.read_bytes(),
                f"pxd\tscript\nPXD1\t{script}\n".encode(),
            )
            self.assertEqual(
                (batch / "manifest_skipped.tsv").read_bytes(),
                b"pxd\treason\n",
            )

    def test_wrapper_runs_scripts_from_lf_and_crlf_manifests(self):
        wrapper = builder.REPO / "assets/slurm/remaining394/retry_array.slurm"
        with TemporaryDirectory() as temp:
            root = Path(temp)
            script = root / "script with spaces.slurm"
            script.write_text('printf "backend=%s\\n" "$XHAMLET_DOWNLOAD_BACKEND"\n')
            for ending in ("\n", "\r\n"):
                with self.subTest(ending=repr(ending)):
                    manifest = root / "manifest.tsv"
                    manifest.write_bytes(
                        f"pxd\tscript{ending}PXD1\t{script}{ending}".encode()
                    )
                    env = os.environ.copy()
                    env.update(SLURM_ARRAY_TASK_ID="1", SLURM_ARRAY_JOB_ID="123")
                    env.pop("XHAMLET_DOWNLOAD_BACKEND", None)
                    result = subprocess.run(
                        ["bash", str(wrapper), str(manifest)],
                        capture_output=True, text=True, env=env,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    log = root / "runs/PXD1/slurm_123_1.log"
                    self.assertEqual(log.read_text(), "backend=wget\n")

    def test_selects_only_retryable_pxds(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            batch, store = root / "batch", root / "store"
            cohort = batch / "cohort"
            cohort.mkdir(parents=True)
            pxds = ["PXD1", "PXD2", "PXD3", "PXD4", "PXD5", "PXD7", "PXD8", "PXD6"]
            for pxd in pxds:
                (cohort / f"{pxd}.slurm").write_text("#!/bin/bash\n")
            with (cohort / "submitted_jobs.csv").open("w", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["pxd", "job_id", "script"])
                writer.writerows([p, i, str(cohort / f"{p}.slurm")] for i, p in enumerate(pxds[:7]))
            (batch / "cancelled_pending_20261118.csv").write_text(
                f"pxd,job_id,script,cohort\nPXD6,9,{cohort / 'PXD6.slurm'},cohort\n"
            )
            (batch / "retry_exclusions.csv").write_text("pxd,reason\nPXD3,HTTP 403\n")
            def mzid(pxd, taxid, crosslinker):
                path = store / pxd / "relink" / f"taxid_{taxid}" / crosslinker / "results" / "fdr" / "results.mzid"
                path.parent.mkdir(parents=True)
                path.write_text("<mzid/>")

            def log(pxd, text):
                run_dir = cohort / "runs" / pxd
                run_dir.mkdir(parents=True)
                (run_dir / "slurm_1.log").write_text(text)

            groups = (
                "INFO - Running ReLink for taxid 9606 (BS3)\n"
                "INFO - Running ReLink for taxid 562 (EDC+sulfo-NHS)\n"
            )
            done = "INFO - Processing complete: 1 succeeded, 0 failed\n"
            # Complete: success line and an mzid for every group it ran.
            mzid("PXD1", "9606", "bs3")
            mzid("PXD1", "562", "edc_sulfo_nhs")
            log("PXD1", groups + done)
            log("PXD4", "java.lang.ArithmeticException: / by zero\n")
            # Left over or partial mzid but the run failed.
            mzid("PXD7", "9606", "bs3")
            log("PXD7", groups + "INFO - Processing complete: 0 succeeded, 1 failed\n")
            # Success reported but one group's output is missing.
            mzid("PXD8", "9606", "bs3")
            log("PXD8", groups + done)

            include, skipped = builder.build(batch, store, {"xHAMLET_PXD2"})

        self.assertEqual([pxd for pxd, _ in include], ["PXD5", "PXD6", "PXD7", "PXD8"])
        self.assertEqual(dict(skipped), {
            "PXD1": "completed",
            "PXD2": "queued or running",
            "PXD3": "HTTP 403",
            "PXD4": "xiSEARCH divide-by-zero",
        })


if __name__ == "__main__":
    unittest.main()
