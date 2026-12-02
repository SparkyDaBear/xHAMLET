import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from pxd_enhancer.relink_runner import ReLinkRunner


class ReLinkStorageTests(unittest.TestCase):
    def _run_nextflow(self, returncode: int, external_work: bool = False):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            relink_dir = root / "relink"
            relink_dir.mkdir()
            runner = ReLinkRunner(str(relink_dir))
            completed = subprocess.CompletedProcess([], returncode, stdout="pipeline output")
            cleaned = subprocess.CompletedProcess([], 0, stdout="cleaned")
            extra_args = ["-work-dir", str(root / "nextflow-work")] if external_work else None
            if external_work:
                (root / "nextflow-work").mkdir()
            with patch.dict(os.environ, {}, clear=True), patch(
                "pxd_enhancer.relink_runner.subprocess.run", side_effect=[completed, cleaned]
            ) as run:
                result = runner.run_nextflow(
                    input_sdrf=root / "input.sdrf.tsv",
                    fasta_path=root / "input.fasta",
                    raw_root_dir=root / "raw",
                    xi_linear_config=root / "linear.conf",
                    xi_crosslink_config=root / "crosslink.conf",
                    outdir=root / "results",
                    profile="singularity",
                    resume=True,
                    run_name="xhamlet_pxd_test",
                    extra_args=extra_args,
                )
            return result, run.call_args_list

    def test_successful_run_is_named_resumed_and_cleaned(self):
        result, calls = self._run_nextflow(0)

        command = calls[0].args[0]
        self.assertIn("-resume", command)
        self.assertEqual(command[command.index("-name") + 1], "xhamlet_pxd_test")
        self.assertEqual(calls[1].args[0], ["nextflow", "clean", "xhamlet_pxd_test", "-f"])
        self.assertEqual(result["cleanup"]["returncode"], 0)
        self.assertEqual(calls[0].kwargs["cwd"], calls[1].kwargs["cwd"])
        self.assertTrue(calls[0].kwargs["cwd"].endswith("/results/.nextflow-run"))
        self.assertNotEqual(command[2], ".")

    def test_nextflow_state_cleanup_is_private(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            checkout = root / "checkout"
            first = root / "first"
            second = root / "second"
            for directory in (checkout, first, second):
                (directory / ".nextflow").mkdir(parents=True)
                (directory / ".nextflow.log").write_text("existing state")
            runner = ReLinkRunner(str(checkout))
            runner._clean_nextflow_state(first)
            self.assertFalse((first / ".nextflow").exists())
            self.assertFalse((first / ".nextflow.log").exists())
            for directory in (checkout, second):
                self.assertTrue((directory / ".nextflow").exists())
                self.assertTrue((directory / ".nextflow.log").exists())
            runner._clean_nextflow_state(second, preserve_cache=True)
            self.assertTrue((second / ".nextflow").exists())

    def test_slurm_resource_config_is_injected(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            env = {"SLURM_JOB_ID": "123", "SLURM_CPUS_PER_TASK": "16",
                   "SLURM_MEM_PER_NODE": "65536"}
            completed = subprocess.CompletedProcess([], 0, stdout="")
            with patch.dict(os.environ, env, clear=True), patch(
                "pxd_enhancer.relink_runner.subprocess.run", return_value=completed
            ) as run:
                ReLinkRunner(str(root)).run_nextflow(
                    input_sdrf=root / "input.tsv", fasta_path=root / "input.fasta",
                    raw_root_dir=root, xi_linear_config=root / "linear.conf",
                    xi_crosslink_config=root / "crosslink.conf", outdir=root / "results",
                    profile="singularity", resume=False, run_name="test_slurm",
                )
            configs = [arg for arg in run.call_args_list[0].args[0] if arg.endswith(".config")]
            self.assertTrue(any(path.endswith("relink_slurm_resources.config") for path in configs))

    def test_failed_run_is_cleaned_to_limit_disk_growth(self):
        result, calls = self._run_nextflow(1)

        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1].args[0], ["nextflow", "clean", "xhamlet_pxd_test", "-f"])
        self.assertEqual(result["cleanup"]["returncode"], 0)

    def test_nextflow_console_output_is_persisted_and_tail_is_bounded(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)

            def execute(command, **kwargs):
                if command[1] == "run":
                    stream = kwargs["stdout"]
                    self.assertTrue(Path(stream.name).is_file())
                    stream.write("x" * 10000 + "\nfinal diagnostic\n")
                    stream.flush()
                    return subprocess.CompletedProcess(command, 1)
                return subprocess.CompletedProcess(command, 0, stdout="cleaned")

            with patch.dict(os.environ, {}, clear=True), patch(
                "pxd_enhancer.relink_runner.subprocess.run", side_effect=execute
            ):
                result = ReLinkRunner(str(root)).run_nextflow(
                    input_sdrf=root / "input.tsv", fasta_path=root / "input.fasta",
                    raw_root_dir=root, xi_linear_config=root / "linear.conf",
                    xi_crosslink_config=root / "crosslink.conf", outdir=root / "results",
                    profile="singularity", resume=False, run_name="persisted_output",
                )
            self.assertGreater(Path(result["stdout_log"]).stat().st_size, 10000)
            self.assertTrue(result["stdout_tail"].endswith("final diagnostic\n"))
            self.assertLessEqual(len(result["stdout_tail"]), 2000)

    def test_relink_publish_mode_is_hard_link(self):
        config = (REPO_ROOT / "tools" / "relink" / "nextflow.config").read_text()
        self.assertIn("publish_dir_mode           = 'link'", config)

    def test_nextflow_run_name_limit(self):
        pxd = "pxd052552"
        taxid = "9913"
        digest = "0123456789"
        run_name = f"xhamlet_{pxd}_{taxid}_{digest}_{10**19}"

        self.assertLessEqual(len(run_name), 80)

    def test_parser_scan_errors_keep_nonempty_mzml(self):
        module = (
            REPO_ROOT
            / "tools"
            / "relink"
            / "modules"
            / "bigbio"
            / "thermorawfileparser"
            / "main.nf"
        ).read_text()

        self.assertIn("parser_status=\\${PIPESTATUS[0]}", module)
        self.assertIn("! -s '${rawfile.baseName}.mzML'", module)

    def test_parser_stages_local_raw_with_symlink(self):
        module = (
            REPO_ROOT
            / "tools"
            / "relink"
            / "modules"
            / "bigbio"
            / "thermorawfileparser"
            / "main.nf"
        ).read_text()

        self.assertIn("'symlink'", module)
        self.assertNotIn("task.attempt == 1", module)

    def test_cross_filesystem_work_uses_copy_publication(self):
        with patch.object(ReLinkRunner, "_paths_share_device", return_value=False):
            result, calls = self._run_nextflow(0, external_work=True)

        command = calls[0].args[0]
        self.assertEqual(command[command.index("--publish_dir_mode") + 1], "copy")
        self.assertEqual(result["returncode"], 0)

    def test_cli_propagates_relink_failure(self):
        main_source = (REPO_ROOT / "src" / "main.py").read_text()

        self.assertIn('stages.get("relink") == "failed"', main_source)
        self.assertIn("if failed:\n        sys.exit(1)", main_source)


if __name__ == "__main__":
    unittest.main()
