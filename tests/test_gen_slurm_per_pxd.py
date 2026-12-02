import csv
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from job_scripts.gen_slurm_per_pxd import (
    generate_slurm_files,
    read_datasets,
    select_datasets,
    submit_slurm_files,
)


class GenerateSlurmTests(unittest.TestCase):
    def test_headerless_keeps_first_accession(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "pxds.csv"
            path.write_text("PXD000001\nPXD000002\n")
            self.assertEqual(
                [row["accession"] for row in read_datasets(path)],
                ["PXD000001", "PXD000002"],
            )

    def test_named_accession_column(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "pxds.csv"
            path.write_text("organism,Accession\nhuman,PXD000001\n")
            self.assertEqual(read_datasets(path)[0]["accession"], "PXD000001")

    def test_invalid_and_duplicate_accessions_rejected(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "pxds.csv"
            for contents in ("accession\n../../bad\n", "PXDs\nPXD000001\nPXD000001\n"):
                with self.subTest(contents=contents):
                    path.write_text(contents)
                    with self.assertRaises(ValueError):
                        read_datasets(path)

    def test_selection_excludes_zero_counts_and_is_deterministic(self):
        datasets = [
            {"accession": f"PXD{i:06d}", "raw_file_count": str(count)}
            for i, count in ((1, 2), (2, 0), (3, 1), (4, 1), (5, 1))
        ]
        selected = select_datasets(datasets, ["PXD000003"], 2, True)
        self.assertEqual([row["accession"] for row in selected], ["PXD000004", "PXD000005"])
        with self.assertRaises(ValueError):
            select_datasets(datasets, count=6)
        with self.assertRaises(ValueError):
            select_datasets([{"accession": "PXD000001"}], sort_by_raw_count=True)

    def test_generates_exactly_50_distinct_jobs_without_student_pxds(self):
        excluded = """
            PXD003737 PXD006246 PXD014738 PXD010963 PXD022119 PXD048965 PXD052923
            PXD055356 PXD017020 PXD021648 PXD063968 PXD022861 PXD025220
        """.split()
        with TemporaryDirectory() as temp:
            paths = generate_slurm_files(
                REPO_ROOT / "assets/templates/xHAMLETfull.slurm",
                REPO_ROOT / "assets/crosslinking_datasets_confident_subset.csv",
                temp, exclude=excluded, count=50, sort_by_raw_count=True,
            )
            self.assertEqual(len(paths), 50)
            self.assertEqual(len({path.stem for path in paths}), 50)
            self.assertFalse(set(excluded) & {path.stem for path in paths})
            with (Path(temp) / "selected_pxds.csv").open() as handle:
                selected = list(csv.DictReader(handle))
            self.assertEqual(sum(int(row["raw_file_count"]) for row in selected), 105)
            for path in paths:
                content = path.read_text()
                self.assertNotIn("{{", content)
                self.assertIn(f"PXD={path.stem}", content)
                self.assertIn("--relink-profile singularity", content)
                self.assertIn("--ntasks=1", content)
                self.assertIn("--cpus-per-task=16", content)
                self.assertIn("--mem=128G", content)
                self.assertIn("--force-taxid 9606", content)
                self.assertIn(str(Path(temp) / "runs" / path.stem), content)
                self.assertTrue((Path(temp) / "runs" / path.stem).is_dir())
                subprocess.run(["bash", "-n", str(path)], check=True)

    def test_rejects_overwrites_and_unknown_placeholders(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "pxds.csv"
            source.write_text("accession\nPXD000001\n")
            template = root / "template.slurm"
            template.write_text("{{PXD}} {{UNKNOWN}}")
            with self.assertRaises(ValueError):
                generate_slurm_files(template, source, root / "jobs")
            template.write_text("{{PXD}}")
            generate_slurm_files(template, source, root / "jobs")
            template.write_text("different {{PXD}}")
            with self.assertRaises(FileExistsError):
                generate_slurm_files(template, source, root / "jobs")

    def test_submission_records_job_ids_and_skips_retries(self):
        with TemporaryDirectory() as temp:
            paths = [Path(temp) / f"PXD{i:06d}.slurm" for i in range(1, 4)]
            responses = [
                subprocess.CompletedProcess([], 0, stdout=f"{i};cluster\n")
                for i in range(101, 104)
            ]
            with patch("job_scripts.gen_slurm_per_pxd.subprocess.run", side_effect=responses) as run, patch(
                "job_scripts.gen_slurm_per_pxd.time.sleep"
            ) as sleep:
                submit_slurm_files(paths, 2, 5)
                submit_slurm_files(paths, 2, 5)
            self.assertEqual(run.call_count, 3)
            sleep.assert_called_once_with(5)
            with (Path(temp) / "submitted_jobs.csv").open() as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual([row["job_id"] for row in rows], ["101", "102", "103"])

    def test_submission_stops_on_failure_and_retains_success(self):
        with TemporaryDirectory() as temp:
            paths = [Path(temp) / f"PXD{i:06d}.slurm" for i in range(1, 4)]
            responses = [
                subprocess.CompletedProcess([], 0, stdout="101\n"),
                subprocess.CalledProcessError(1, ["sbatch"], stderr="quota exceeded"),
            ]
            with patch("job_scripts.gen_slurm_per_pxd.subprocess.run", side_effect=responses) as run:
                with self.assertRaises(subprocess.CalledProcessError):
                    submit_slurm_files(paths, 1, 0)
            self.assertEqual(run.call_count, 2)
            with (Path(temp) / "submitted_jobs.csv").open() as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["pxd"], "PXD000001")

    def test_concurrency_limit_builds_independent_dependency_chains(self):
        with TemporaryDirectory() as temp:
            paths = [Path(temp) / f"PXD{i:06d}.slurm" for i in range(1, 6)]
            responses = [
                subprocess.CompletedProcess([], 0, stdout=f"{i}\n")
                for i in range(101, 106)
            ]
            with patch("job_scripts.gen_slurm_per_pxd.subprocess.run", side_effect=responses) as run:
                submit_slurm_files(paths, 1, 0, max_concurrent=2)
            commands = [call.args[0] for call in run.call_args_list]
            self.assertFalse(any("--dependency" in arg for arg in commands[0]))
            self.assertFalse(any("--dependency" in arg for arg in commands[1]))
            for index, predecessor in ((2, 101), (3, 102), (4, 103)):
                self.assertIn(f"--dependency=afterany:{predecessor}", commands[index])


if __name__ == "__main__":
    unittest.main()
