import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pxd_enhancer import raw_processor
from pxd_enhancer.raw_processor import RawFileProcessor, is_complete_raw
from pxd_enhancer.extractor import PXDMetadataEnhancer, select_relink_raws
from pxd_enhancer.relink_runner import ReLinkRunner


class RawDownloadResumeTests(unittest.TestCase):
    def test_pipeline_launches_verified_subset_and_reports_partial(self):
        for have_valid in (True, False):
            with self.subTest(have_valid=have_valid), TemporaryDirectory() as temp:
                root = Path(temp)
                dirs = {name: root / name for name in ("work", "assessment", "sdrf", "configs")}
                for directory in dirs.values():
                    directory.mkdir()
                if have_valid:
                    (dirs["work"] / "good.raw").write_bytes(b"good")
                (dirs["work"] / "short.raw").write_bytes(b"short")
                files = [
                    {"fileName": "good.raw", "fileSizeBytes": 4, "ftpUrl": "https://example.org/good"},
                    {"fileName": "short.raw", "fileSizeBytes": 10, "ftpUrl": "https://example.org/short"},
                ]
                enhancer = PXDMetadataEnhancer.__new__(PXDMetadataEnhancer)
                enhancer.store = MagicMock()
                enhancer.store.get_subdirs.return_value = dirs
                enhancer.store.get_pxd_dir.return_value = root
                enhancer.store.base_dir = root
                enhancer._fetch_and_cache_pride = MagicMock(return_value={"files": {"files": files}})
                enhancer._extract_publication_info = MagicMock(return_value=(None, []))
                enhancer.ncbi = None
                enhancer._extract_text_sections_from_pride = MagicMock(return_value={})
                enhancer._merge_text_sections = MagicMock(return_value={})
                enhancer._combine_text_sections = MagicMock(return_value="")
                enhancer._query_llm_with_prompts = MagicMock(return_value={})
                enhancer._compile_results = MagicMock(side_effect=lambda p, pride, pub, llm, result: result)
                enhancer.prompts = MagicMock()
                enhancer.prompts.list_prompts.return_value = []
                enhancer.xi_config_gen = MagicMock()
                enhancer.xi_config_gen.get_dataset_crosslinker_names.return_value = []
                enhancer.xi_config_gen.generate_configs.return_value = ("cross", "linear")
                enhancer.xi_config_gen.save_configs.return_value = (root / "cross.conf", root / "linear.conf")
                enhancer.relink_runner = MagicMock()
                with patch("pxd_enhancer.extractor.RawFileProcessor") as processor, \
                     patch("pxd_enhancer.extractor.AssessorRunner"), \
                     patch("pxd_enhancer.extractor.SDRFWriter"), \
                     patch("pxd_enhancer.extractor.subprocess.run",
                           return_value=subprocess.CompletedProcess([], 0, stdout="", stderr="")):
                    processor.return_value.run.return_value = {
                        "files_total": 2, "files_processed": 1 if have_valid else 0,
                        "files_failed": 1 if have_valid else 2, "per_file": [],
                    }
                    result = enhancer.process_pxd("PXD000001", relink=True)
                self.assertEqual(result["stages"]["relink"], "partial" if have_valid else "failed")
                self.assertEqual(result["relink_input_coverage"]["eligible"], int(have_valid))
                self.assertEqual(len(result["relink_input_coverage"]["skipped"]), 1 if have_valid else 2)
                if have_valid:
                    self.assertEqual(enhancer.relink_runner.run_for_pxd.call_args.kwargs["raw_paths"],
                                     [dirs["work"] / "good.raw"])
                else:
                    enhancer.relink_runner.run_for_pxd.assert_not_called()

    def test_selects_only_pride_size_verified_raws(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            for name, content in (
                ("good.raw", b"1234"), ("short.raw", b"123"),
                ("marked.raw", b"1234"), ("unknown.raw", b"1234"),
                ("archive.raw", b"1234"),
            ):
                (root / name).write_bytes(content)
            (root / "marked.raw.aria2").touch()
            files = [
                {"fileName": "good.raw", "fileSizeBytes": 4},
                {"fileName": "short.raw", "fileSizeBytes": 4},
                {"fileName": "marked.raw", "fileSizeBytes": 4},
                {"fileName": "missing.raw", "fileSizeBytes": 4},
                {"fileName": "unknown.raw"},
                {"fileName": "archive.raw", "fileSizeBytes": 4, "extractedFromArchive": True},
            ]
            ready, skipped = select_relink_raws(root, files, None)
            self.assertEqual(ready, [root / "good.raw"])
            self.assertEqual([item["filename"] for item in skipped],
                             [item["fileName"] for item in files[1:]])
            self.assertEqual(skipped[-1]["reason"], "missing PRIDE RAW size")
            ready, skipped = select_relink_raws(root, files, 2)
            self.assertEqual(len(ready), 1)
            self.assertEqual(len(skipped), 1)
            ready, skipped = select_relink_raws(root, files[1:], None)
            self.assertEqual(ready, [])
            self.assertEqual(len(skipped), 5)

    def test_cached_metadata_does_not_hide_wrong_size_raw(self):
        with TemporaryDirectory() as temp:
            processor = RawFileProcessor("PXD000001", Path(temp), require_raw=True)
            (processor.assessment_dir / "test-metadata.json").write_text("{}")
            (processor.work_dir / "test.raw").write_bytes(b"short")
            with patch.object(processor, "_download_file", return_value=False) as download:
                result = processor._process_single_file(
                    "test.raw", "https://example.org/test.raw", 1, 1, {"test.raw"}, 10
                )
            download.assert_called_once_with("https://example.org/test.raw", "test.raw", 10)
            self.assertEqual(result["status"], "failed")

    def test_wget_success_with_wrong_size_keeps_partial(self):
        with TemporaryDirectory() as temp:
            processor = RawFileProcessor("PXD000001", Path(temp), download_backend="wget")
            part = processor.work_dir / "test.raw.part"
            part.write_bytes(b"short")
            completed = subprocess.CompletedProcess([], 0, stdout="", stderr="")
            with patch("pxd_enhancer.raw_processor.subprocess.run", return_value=completed):
                self.assertFalse(processor._download_file("https://example.org/test.raw", "test.raw", 10))
            self.assertTrue(part.exists())
            self.assertFalse((processor.work_dir / "test.raw").exists())

    def test_relink_processing_skips_unknown_pride_sizes(self):
        with TemporaryDirectory() as temp:
            processor = RawFileProcessor("PXD000001", Path(temp), require_raw=True, skip_spectral=True)
            files = [
                {"fileName": "unknown.raw", "ftpUrl": "https://example.org/unknown.raw"},
                {"fileName": "archive.raw", "fileSizeBytes": 4, "extractedFromArchive": True},
            ]
            with patch.object(processor, "_process_single_file") as process:
                summary = processor.run(files)
            process.assert_not_called()
            self.assertEqual(summary["files_processed"], 0)
            self.assertEqual([r["status"] for r in summary["per_file"]],
                             ["skipped_no_pride_size", "skipped_no_pride_size"])

    def test_pride_ftp_uses_https_and_resumes_partial_downloads(self):
        with TemporaryDirectory() as temp:
            processor = RawFileProcessor("PXD000001", Path(temp))
            (processor.work_dir / "test.raw").write_bytes(b"raw data")
            completed = subprocess.CompletedProcess([], 0, stdout="", stderr="")
            with patch("pxd_enhancer.raw_processor.subprocess.run", return_value=completed) as run:
                self.assertTrue(processor._download_file(
                    "ftp://ftp.pride.ebi.ac.uk/pride/test.raw", "test.raw"
                ))
            command = run.call_args.args[0]
            self.assertEqual(command[-1], "https://ftp.pride.ebi.ac.uk/pride/test.raw")
            self.assertIn("--continue=true", command)
            self.assertNotIn("--retry-on-http-error=429,500,502,503,504", command)

    def test_relink_does_not_skip_missing_or_partial_raw_with_cached_metadata(self):
        for partial in (False, True):
            with self.subTest(partial=partial), TemporaryDirectory() as temp:
                processor = RawFileProcessor("PXD000001", Path(temp), require_raw=True)
                (processor.assessment_dir / "test-metadata.json").write_text("{}")
                if partial:
                    (processor.work_dir / "test.raw").write_bytes(b"incomplete")
                    (processor.work_dir / "test.raw.aria2").write_bytes(b"progress")
                with patch.object(processor, "_download_file", return_value=False) as download:
                    result = processor._process_single_file(
                        "test.raw", "https://example.org/test.raw", 1, 1, {"test.raw"}
                    )
                download.assert_called_once()
                self.assertEqual(result["status"], "failed")

    def test_metadata_only_retains_cached_skip_behavior(self):
        with TemporaryDirectory() as temp:
            processor = RawFileProcessor("PXD000001", Path(temp))
            (processor.assessment_dir / "test-metadata.json").write_text("{}")
            with patch.object(processor, "_download_file") as download:
                result = processor._process_single_file(
                    "test.raw", "", 1, 1, {"test.raw"}
                )
            download.assert_not_called()
            self.assertEqual(result["status"], "skipped_existing")

    def test_download_failure_logs_stdout_diagnostics(self):
        with TemporaryDirectory() as temp:
            processor = RawFileProcessor("PXD000001", Path(temp))
            completed = subprocess.CompletedProcess([], 1, stdout="transfer failed", stderr="")
            with patch("pxd_enhancer.raw_processor.subprocess.run", return_value=completed), patch(
                "pxd_enhancer.raw_processor.time.sleep"
            ), self.assertLogs(
                "pxd_enhancer.raw_processor", level="ERROR"
            ) as logs:
                self.assertFalse(processor._download_file("https://example.org/test.raw", "test.raw"))
            self.assertIn("transfer failed", logs.output[0])

    def test_transient_connection_failure_is_retried_then_succeeds(self):
        with TemporaryDirectory() as temp:
            processor = RawFileProcessor("PXD000001", Path(temp))
            (processor.work_dir / "test.raw").write_bytes(b"complete")
            responses = [
                subprocess.CompletedProcess([], 1, stdout="Connection refused", stderr=""),
                subprocess.CompletedProcess([], 0, stdout="", stderr=""),
            ]
            with patch("pxd_enhancer.raw_processor.subprocess.run", side_effect=responses) as run, patch(
                "pxd_enhancer.raw_processor.time.sleep"
            ) as sleep:
                self.assertTrue(processor._download_file("https://example.org/test.raw", "test.raw"))
            self.assertEqual(run.call_count, 2)
            sleep.assert_called_once()
            self.assertTrue(30 <= sleep.call_args.args[0] <= 37.5)

    def test_retries_are_bounded_and_permanent_errors_fail_immediately(self):
        for code, count in ((1, raw_processor.DOWNLOAD_ATTEMPTS), (3, 1)):
            with self.subTest(code=code), TemporaryDirectory() as temp:
                processor = RawFileProcessor("PXD000001", Path(temp))
                completed = subprocess.CompletedProcess([], code, stdout="failed", stderr="")
                with patch("pxd_enhancer.raw_processor.subprocess.run", return_value=completed) as run, patch(
                    "pxd_enhancer.raw_processor.time.sleep"
                ) as sleep:
                    self.assertFalse(processor._download_file("https://example.org/test.raw", "test.raw"))
                self.assertEqual(run.call_count, count)
                self.assertEqual(sleep.call_count, count - 1)

    def test_http_service_unavailable_is_retried(self):
        with TemporaryDirectory() as temp:
            processor = RawFileProcessor("PXD000001", Path(temp))
            (processor.work_dir / "test.raw").write_bytes(b"complete")
            responses = [
                subprocess.CompletedProcess([], 22, stdout="errorCode=22 status=503", stderr=""),
                subprocess.CompletedProcess([], 0, stdout="", stderr=""),
            ]
            with patch("pxd_enhancer.raw_processor.subprocess.run", side_effect=responses) as run, patch(
                "pxd_enhancer.raw_processor.time.sleep"
            ):
                self.assertTrue(processor._download_file("https://example.org/test.raw", "test.raw"))
            self.assertEqual(run.call_count, 2)

    def test_bad_http_response_without_status_is_retried(self):
        with TemporaryDirectory() as temp:
            processor = RawFileProcessor("PXD000001", Path(temp))
            (processor.work_dir / "test.raw").write_bytes(b"complete")
            responses = [
                subprocess.CompletedProcess([], 22, stdout="", stderr=""),
                subprocess.CompletedProcess([], 0, stdout="", stderr=""),
            ]
            with patch("pxd_enhancer.raw_processor.subprocess.run", side_effect=responses) as run, patch(
                "pxd_enhancer.raw_processor.time.sleep"
            ):
                self.assertTrue(processor._download_file("https://example.org/test.raw", "test.raw"))
            self.assertEqual(run.call_count, 2)

    def test_wget_downloads_to_part_file_and_renames_on_success(self):
        with TemporaryDirectory() as temp:
            processor = RawFileProcessor("PXD000001", Path(temp), download_backend="wget")
            part = processor.work_dir / "test.raw.part"

            def fake_wget(cmd, **kwargs):
                part.write_bytes(b"raw data")
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            with patch("pxd_enhancer.raw_processor.subprocess.run", side_effect=fake_wget) as run:
                self.assertTrue(processor._download_file(
                    "ftp://ftp.pride.ebi.ac.uk/pride/test.raw", "test.raw"
                ))
            command = run.call_args.args[0]
            self.assertEqual(command[0], "wget")
            self.assertEqual(command[-1], "https://ftp.pride.ebi.ac.uk/pride/test.raw")
            self.assertIn("--continue", command)
            self.assertIn(f"--output-document={part}", command)
            self.assertFalse(part.exists())
            self.assertEqual((processor.work_dir / "test.raw").read_bytes(), b"raw data")

    def test_wget_discards_unresumable_aria2c_partial(self):
        with TemporaryDirectory() as temp:
            processor = RawFileProcessor("PXD000001", Path(temp), download_backend="wget")
            (processor.work_dir / "test.raw").write_bytes(b"\0" * 8)
            (processor.work_dir / "test.raw.aria2").write_bytes(b"progress")
            failed = subprocess.CompletedProcess([], 8, stdout="", stderr="ERROR 404: Not Found.")
            with patch("pxd_enhancer.raw_processor.subprocess.run", return_value=failed) as run:
                self.assertFalse(processor._download_file("https://example.org/test.raw", "test.raw"))
            self.assertEqual(run.call_count, 1)
            self.assertFalse((processor.work_dir / "test.raw").exists())
            self.assertFalse((processor.work_dir / "test.raw.aria2").exists())

    def test_wget_network_and_server_overload_errors_are_retried(self):
        for code, stderr in ((4, "failed: Connection refused."), (8, "ERROR 503: Service Unavailable.")):
            with self.subTest(code=code), TemporaryDirectory() as temp:
                processor = RawFileProcessor("PXD000001", Path(temp), download_backend="wget")
                part = processor.work_dir / "test.raw.part"
                responses = iter([subprocess.CompletedProcess([], code, stdout="", stderr=stderr)])

                def fake_wget(cmd, **kwargs):
                    try:
                        return next(responses)
                    except StopIteration:
                        part.write_bytes(b"raw data")
                        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

                with patch("pxd_enhancer.raw_processor.subprocess.run", side_effect=fake_wget) as run, patch(
                    "pxd_enhancer.raw_processor.time.sleep"
                ):
                    self.assertTrue(processor._download_file("https://example.org/test.raw", "test.raw"))
                self.assertEqual(run.call_count, 2)

    def test_retry_backoff_grows_and_is_capped(self):
        with patch("pxd_enhancer.raw_processor.random.uniform", return_value=0):
            delays = [raw_processor.retry_delay(n) for n in range(1, 8)]
        self.assertEqual(delays, [30, 60, 120, 240, 480, 600, 600])

    def test_consecutive_failures_cool_down_and_failed_files_get_a_final_pass(self):
        files = [{"fileName": f"f{i}.raw", "ftpUrl": f"https://example.org/f{i}.raw"} for i in range(5)]
        attempts = {}

        def process(filename, *args):
            attempts[filename] = attempts.get(filename, 0) + 1
            failed = filename in {"f0.raw", "f1.raw", "f2.raw"} and attempts[filename] == 1
            return {"filename": filename, "status": "failed" if failed else "success"}

        with TemporaryDirectory() as temp:
            processor = RawFileProcessor("PXD000001", Path(temp), skip_spectral=True)
            with patch.object(processor, "select_files_for_assessment", return_value={f["fileName"] for f in files}), \
                    patch.object(processor, "_process_single_file", side_effect=process), \
                    patch("pxd_enhancer.raw_processor.time.sleep") as sleep:
                summary = processor.run(files)
        self.assertEqual(attempts, {"f0.raw": 2, "f1.raw": 2, "f2.raw": 2, "f3.raw": 1, "f4.raw": 1})
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(summary["files_failed"], 0)

    def test_phase1_aborts_after_repeated_cooldowns_without_success(self):
        files = [{"fileName": f"f{i}.raw", "ftpUrl": "https://example.org/x"} for i in range(20)]
        with TemporaryDirectory() as temp:
            processor = RawFileProcessor("PXD000001", Path(temp), skip_spectral=True)
            with patch.object(processor, "select_files_for_assessment", return_value={f["fileName"] for f in files}), \
                    patch.object(processor, "_process_single_file",
                                 side_effect=lambda name, *a: {"filename": name, "status": "failed"}) as single, \
                    patch("pxd_enhancer.raw_processor.time.sleep") as sleep:
                processor.run(files)
        limit = raw_processor.MAX_CONSECUTIVE_FAILURES * (raw_processor.MAX_COOLDOWNS + 1)
        self.assertEqual(single.call_count, limit)
        self.assertEqual(sleep.call_count, raw_processor.MAX_COOLDOWNS)

    def test_success_exit_with_partial_marker_is_rejected(self):
        with TemporaryDirectory() as temp:
            processor = RawFileProcessor("PXD000001", Path(temp))
            raw = processor.work_dir / "test.raw"
            raw.write_bytes(b"partial")
            raw.with_name("test.raw.aria2").touch()
            completed = subprocess.CompletedProcess([], 0, stdout="", stderr="")
            with patch("pxd_enhancer.raw_processor.subprocess.run", return_value=completed):
                self.assertFalse(processor._download_file("https://example.org/test.raw", "test.raw"))
            self.assertFalse(is_complete_raw(raw))

    def test_relink_rejects_incomplete_raw_before_launch(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            raw = root / "test.raw"
            raw.write_bytes(b"partial")
            raw.with_name("test.raw.aria2").touch()
            with patch("pxd_enhancer.relink_runner.subprocess.run") as run:
                with self.assertRaisesRegex(ValueError, "complete RAW"):
                    ReLinkRunner(str(root)).run_for_pxd(
                        "PXD000001", root / "input.tsv", [raw],
                        root / "linear.conf", root / "crosslink.conf", root,
                    )
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
