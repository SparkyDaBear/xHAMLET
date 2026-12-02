import os
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pxd_enhancer.relink_runner import ReLinkRunner


class FakeResponse:
    status_code = 200

    def __init__(self, chunks, fail_after=None):
        self.chunks, self.fail_after = chunks, fail_after

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size=None):
        for index, chunk in enumerate(self.chunks):
            if self.fail_after is not None and index == self.fail_after:
                raise requests.exceptions.ChunkedEncodingError("Response ended prematurely")
            yield chunk


GOOD = [b">sp|P1|ONE\nMKV\n", b">sp|P2|TWO\nLLL\n"]


class UniProtCacheTests(unittest.TestCase):
    def runner(self, root):
        return ReLinkRunner(str(root), uniprot_cache_dir=str(root / "cache"))

    def test_taxid_is_downloaded_once_and_shared_between_pxds(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            runner = self.runner(root)
            with patch("pxd_enhancer.relink_runner.requests.get", return_value=FakeResponse(GOOD)) as get:
                first = runner.fetch_fasta_for_taxid("9606", root / "PXD1" / "fasta")
                second = runner.fetch_fasta_for_taxid("9606", root / "PXD2" / "fasta")
            self.assertEqual(get.call_count, 1)
            self.assertEqual(first.read_bytes(), b"".join(GOOD))
            self.assertEqual(second.read_bytes(), first.read_bytes())
            self.assertTrue(os.path.samefile(first, second))
            self.assertTrue((root / "cache" / "taxid_9606_reviewed.json").is_file())
            self.assertFalse(list((root / "cache").glob("*.tmp")))

    def test_existing_per_pxd_fasta_is_used_without_touching_the_cache(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "PXD1" / "fasta" / "taxid_9606.fasta"
            target.parent.mkdir(parents=True)
            target.write_bytes(b">x\nAAA\n")
            with patch("pxd_enhancer.relink_runner.requests.get") as get:
                self.assertEqual(self.runner(root).fetch_fasta_for_taxid("9606", target.parent), target)
            get.assert_not_called()

    def test_stream_that_breaks_midway_is_restarted(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            responses = [FakeResponse(GOOD, fail_after=1), FakeResponse(GOOD)]
            with patch("pxd_enhancer.relink_runner.requests.get", side_effect=responses) as get, patch(
                "pxd_enhancer.relink_runner.time.sleep"
            ):
                path = self.runner(root).fetch_fasta_for_taxid("9606", root / "PXD1" / "fasta")
            self.assertEqual(get.call_count, 2)
            self.assertEqual(path.read_bytes(), b"".join(GOOD))
            self.assertFalse(list((root / "cache").glob("*.tmp")))

    def test_failed_download_leaves_no_cache_entry(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            with patch(
                "pxd_enhancer.relink_runner.requests.get", return_value=FakeResponse([b"<html>nope</html>"])
            ):
                with self.assertRaisesRegex(RuntimeError, "No FASTA entries"):
                    self.runner(root).fetch_fasta_for_taxid("9606", root / "PXD1" / "fasta")
            self.assertFalse(list((root / "cache").glob("*.fasta")))

    def test_concurrent_runs_download_once(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            calls = []

            def slow_get(*args, **kwargs):
                calls.append(1)
                threading.Event().wait(0.2)
                return FakeResponse(GOOD)

            results = []

            def worker(name):
                results.append(self.runner(root).fetch_fasta_for_taxid("9606", root / name / "fasta"))

            with patch("pxd_enhancer.relink_runner.requests.get", side_effect=slow_get):
                threads = [threading.Thread(target=worker, args=(f"PXD{i}",)) for i in range(4)]
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join()
            self.assertEqual(len(calls), 1)
            self.assertEqual(len(results), 4)
            self.assertTrue(all(path.read_bytes() == b"".join(GOOD) for path in results))


if __name__ == "__main__":
    unittest.main()
