import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from prepare_af3_ppi_jobs import has_relink_results, read_pxds


class PrepareAF3Tests(unittest.TestCase):
    def test_pxds_from_args_and_file_are_normalized_and_deduplicated(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "pxds.txt"
            path.write_text("pxd000002, PXD000003  # done\n\n# comment\nPXD000001\n")
            self.assertEqual(
                read_pxds(["PXD000001", "pxd000002"], path),
                ["PXD000001", "PXD000002", "PXD000003"],
            )

    def test_invalid_accession_is_rejected(self):
        with self.assertRaises(SystemExit):
            read_pxds(["PXD12"], None)

    def test_relink_results_detected_only_with_mzid(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "PXD000001" / "relink" / "taxid_9606" / "bs3" / "results" / "fdr").mkdir(parents=True)
            (root / "PXD000002" / "relink").mkdir(parents=True)
            (root / "PXD000001" / "relink" / "taxid_9606" / "bs3" / "results" / "fdr" / "results.mzid").write_text("<x/>")
            self.assertTrue(has_relink_results(root, "PXD000001"))
            self.assertFalse(has_relink_results(root, "PXD000002"))
            self.assertFalse(has_relink_results(root, "PXD000003"))


if __name__ == "__main__":
    unittest.main()
