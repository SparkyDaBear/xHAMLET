import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pxd_enhancer.relink_runner import ReLinkRunner


class ProjectFastaTests(unittest.TestCase):
    def test_multiple_cached_fastas_are_combined_in_filename_order(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "a.fa").write_bytes(b">shared\nAAA")
            (root / "b.fasta").write_bytes(b">shared\nBBB\n")
            files = [
                {"fileName": "b.fasta", "ftpUrl": "ftp://example.org/b.fasta"},
                {"fileName": "a.fa", "ftpUrl": "ftp://example.org/a.fa"},
            ]
            runner = ReLinkRunner()
            with patch("pxd_enhancer.relink_runner.requests.get") as get:
                result = runner.fetch_project_fasta(files, root)
                self.assertEqual(result.read_bytes(), b">shared\nAAA\n>shared\nBBB\n\n")
                self.assertEqual(runner.fetch_project_fasta(files[::-1], root), result)
                (root / "a.fa").write_bytes(b">shared\nCCC")
                runner.fetch_project_fasta(files, root)
                self.assertIn(b"CCC", result.read_bytes())
            get.assert_not_called()
            self.assertFalse(list(root.glob("*.tmp")))

    def test_downloads_all_sources_and_combines(self):
        with TemporaryDirectory() as temp:
            files = [
                {"fileName": "a.fa", "ftpUrl": "ftp://example.org/a.fa"},
                {"fileName": "b.fas", "ftpUrl": "ftp://example.org/b.fas"},
            ]
            responses = []
            for content in (b">a\nAAA\n", b">b\nBBB\n"):
                response = Mock()
                response.iter_content.return_value = [content]
                responses.append(response)
            with patch("pxd_enhancer.relink_runner.requests.get", side_effect=responses) as get:
                result = ReLinkRunner().fetch_project_fasta(files, Path(temp))
            self.assertEqual(get.call_count, 2)
            self.assertTrue(all(call.args[0].startswith("https://") for call in get.call_args_list))
            self.assertEqual(result.read_bytes(), b">a\nAAA\n\n>b\nBBB\n\n")

    def test_single_and_no_supplied_fasta_preserve_behavior(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            runner = ReLinkRunner()
            self.assertIsNone(runner.fetch_project_fasta(None, root))
            self.assertIsNone(runner.fetch_project_fasta([{"fileName": "other.txt"}], root))
            source = root / "one.fasta"
            source.write_bytes(b">one\nAAA\n")
            result = runner.fetch_project_fasta(
                [{"fileName": "one.fasta", "ftpUrl": "ftp://example.org/one.fasta"}], root
            )
            self.assertEqual(result, source)

    def test_invalid_source_prevents_combination(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "a.fa").write_bytes(b">a\nAAA\n")
            (root / "b.fa").write_bytes(b"<html>not FASTA</html>")
            files = [
                {"fileName": name, "ftpUrl": "ftp://example.org/" + name}
                for name in ("a.fa", "b.fa")
            ]
            with self.assertRaisesRegex(RuntimeError, "not a FASTA"):
                ReLinkRunner().fetch_project_fasta(files, root)
            self.assertFalse(list(root.glob("combined*")))

    def test_download_failure_does_not_create_partial_combination(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            files = [
                {"fileName": name, "ftpUrl": "ftp://example.org/" + name}
                for name in ("a.fa", "b.fa")
            ]
            (root / "a.fa").write_bytes(b">a\nAAA")
            with patch(
                "pxd_enhancer.relink_runner.requests.get", side_effect=RuntimeError("transfer failed")
            ):
                with self.assertRaisesRegex(RuntimeError, "transfer failed"):
                    ReLinkRunner().fetch_project_fasta(files, root)
            self.assertFalse(list(root.glob("combined*")))
            self.assertFalse(list(root.glob("*.tmp")))


    def test_bom_and_crlf_fasta_is_normalized(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "a.fasta").write_bytes(b"\xef\xbb\xbf>A\r\nMKV\r\n\r\n>B\r\nLLL")
            files = [{"fileName": "a.fasta", "ftpUrl": "ftp://example.org/a.fasta"}]
            result = ReLinkRunner().fetch_project_fasta(files, root)
            self.assertEqual(result.read_bytes(), b">A\nMKV\n\n>B\nLLL")
            self.assertFalse(list(root.glob("*.tmp")))

    def test_bom_fasta_passes_download_check(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            response = Mock()
            response.iter_content.return_value = [b"\xef\xbb\xbf>A\r\nMKV\r\n"]
            files = [{"fileName": "a.fasta", "ftpUrl": "ftp://example.org/a.fasta"}]
            with patch("pxd_enhancer.relink_runner.requests.get", return_value=response):
                result = ReLinkRunner().fetch_project_fasta(files, root)
            self.assertEqual(result.read_bytes(), b">A\nMKV\n")

    def test_force_taxid_replaces_sdrf_taxids(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            raw = root / "a.raw"
            raw.write_bytes(b"raw")
            sdrf = root / "x.sdrf.tsv"
            sdrf.write_text(
                "source name\tcharacteristics[organism]\tcomment[data file]\n"
                "s\tNT=Bacillus;AC=NCBITaxon:1273\ta.raw\n"
            )
            runner = ReLinkRunner(str(root))
            with patch("pxd_enhancer.relink_runner.shutil.which", return_value="nextflow"), patch.object(
                runner, "fetch_project_fasta", return_value=None
            ), patch.object(
                runner, "fetch_fasta_for_taxid", return_value=root / "t.fasta"
            ) as fetch, patch.object(
                runner, "run_nextflow", return_value={"returncode": 0}
            ), patch("pxd_enhancer.relink_runner.subprocess.run") as export:
                result = runner.run_for_pxd(
                    "PXD000001", sdrf, [raw], root / "l.conf", root / "x.conf", root,
                    force_taxid="9606",
                )
                self.assertEqual(fetch.call_args.args[0], "9606")
                self.assertEqual(result["taxids_detected"], ["9606"])
                command = export.call_args.args[0]
                self.assertIn("export_search_results.py", command[1])
                self.assertIn("--result-dir", command)
                self.assertTrue(export.call_args.kwargs["check"])
                with self.assertRaisesRegex(ValueError, "numeric"):
                    runner.run_for_pxd(
                        "PXD000001", sdrf, [raw], root / "l.conf", root / "x.conf", root,
                        force_taxid="human",
                    )

    def test_relink_schema_accepts_uppercase_fasta_extension(self):
        schema = json.loads(
            (Path(__file__).resolve().parents[1] / "tools/relink/nextflow_schema.json").read_text()
        )
        pattern = schema["definitions"]["reference_options"]["properties"]["fasta"]["pattern"]
        for name in ("/a/db.fasta", "/a/db.FASTA", "/a/db.fa", "/a/db.fas.gz", "/a/db.Fasta"):
            self.assertRegex(name, pattern)
        self.assertNotRegex("/a/db.txt", pattern)


if __name__ == "__main__":
    unittest.main()
