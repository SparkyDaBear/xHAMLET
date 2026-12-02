import csv
import json
import sqlite3
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import build_af3_ppi_jobs
from build_af3_ppi_jobs import PairEvidence, find_search_fastas, load_search_sequences, record_crosslink


def make_row(alpha_seq, beta_seq, alpha_pos, beta_pos, score):
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    return connection.execute(
        "SELECT ? AS alpha_sequence, ? AS beta_sequence, ? AS alpha_positions, ? AS beta_positions, ? AS xi_score",
        (alpha_seq, beta_seq, json.dumps(alpha_pos), json.dumps(beta_pos), score),
    ).fetchone()


class AF3PairTests(unittest.TestCase):
    def test_crosslinks_are_oriented_to_sorted_protein_pair_and_deduplicated(self):
        evidence = PairEvidence("P1", "P2")
        forward = make_row("AAAK", "BBBK", ["P1:3-6"], ["P2:10-13"], 5.0)
        reverse = make_row("BBBK", "AAAK", ["P2:10-13"], ["P1:3-6"], 7.5)
        record_crosslink(evidence, forward, ["P1"], ["P2"])
        record_crosslink(evidence, reverse, ["P2"], ["P1"])
        self.assertEqual(len(evidence.crosslinks), 1)
        entry = next(iter(evidence.crosslinks.values()))
        self.assertEqual((entry["peptide_a"], entry["peptide_b"]), ("AAAK", "BBBK"))
        self.assertEqual((entry["positions_a"], entry["positions_b"]), ("3-6", "10-13"))
        self.assertEqual(entry["n_psms"], 2)
        self.assertEqual(entry["max_xi_score"], 7.5)

    def test_sequences_come_from_every_search_fasta_case_insensitively(self):
        with TemporaryDirectory() as temp:
            fasta_dir = Path(temp) / "relink" / "fasta"
            fasta_dir.mkdir(parents=True)
            (fasta_dir / "a.fasta").write_text(">sp|P1|ONE\nMKV\n", encoding="utf-8")
            (fasta_dir / "b.FASTA").write_bytes(b"\xef\xbb\xbf>P2 two\nLLL\n")
            (fasta_dir / "notes.txt").write_text(">P3\nXXX\n", encoding="utf-8")
            sequences = load_search_sequences(find_search_fastas(Path(temp)))
        self.assertEqual(sequences["P1"], "MKV")
        self.assertEqual(sequences["P2"], "LLL")
        self.assertNotIn("P3", sequences)


class AF3DedupeTests(unittest.TestCase):
    def build_catalog(self, path, rows):
        connection = sqlite3.connect(path)
        connection.executescript(
            """
            CREATE TABLE project (project_id INTEGER, accession TEXT);
            CREATE TABLE pipeline_run (pipeline_run_id INTEGER, project_id INTEGER);
            CREATE TABLE search_run (search_run_id INTEGER, pipeline_run_id INTEGER);
            CREATE TABLE mzid_document (mzid_document_id INTEGER, search_run_id INTEGER);
            CREATE TABLE crosslink_match (
                crosslink_match_id INTEGER PRIMARY KEY, mzid_document_id INTEGER, alpha_proteins TEXT,
                beta_proteins TEXT, alpha_sequence TEXT, beta_sequence TEXT, alpha_positions TEXT,
                beta_positions TEXT, xi_score REAL, pass_threshold INTEGER);
            """
        )
        for index, (pxd, alpha, beta) in enumerate(rows, start=1):
            connection.execute("INSERT INTO project VALUES (?, ?)", (index, pxd))
            connection.execute("INSERT INTO pipeline_run VALUES (?, ?)", (index, index))
            connection.execute("INSERT INTO search_run VALUES (?, ?)", (index, index))
            connection.execute("INSERT INTO mzid_document VALUES (?, ?)", (index, index))
            connection.execute(
                "INSERT INTO crosslink_match VALUES (?, ?, ?, ?, 'AAAK', 'BBBK', ?, ?, 5.0, 1)",
                (index, index, json.dumps([alpha]), json.dumps([beta]),
                 json.dumps([f"{alpha}:1-4"]), json.dumps([f"{beta}:1-4"])),
            )
        connection.commit()
        connection.close()

    def write_fasta(self, data_dir, pxd, records):
        fasta_dir = data_dir / pxd / "relink" / "fasta"
        fasta_dir.mkdir(parents=True)
        (fasta_dir / "db.fasta").write_text("".join(f">{k}\n{v}\n" for k, v in records.items()), encoding="utf-8")

    def run_builder(self, root, *extra):
        out = root / "out"
        argv = ["build_af3_ppi_jobs.py", "--database-path", str(root / "db.sqlite3"), "--data-dir", str(root / "store"),
                "--out-dir", str(out), "--dedupe-pairs", "--commands-file", str(out / "commands.txt"),
                "--matches-file", str(out / "matches.tsv"), "--prediction-dir", str(root / "previous"), *extra]
        old_argv, sys.argv = sys.argv, argv
        try:
            self.assertEqual(build_af3_ppi_jobs.main(), 0)
        finally:
            sys.argv = old_argv
        commands = (out / "commands.txt").read_text().splitlines()
        with (out / "matches.tsv").open() as handle:
            matches = list(csv.DictReader(handle, delimiter="\t"))
        return commands, matches

    def test_pair_is_predicted_once_across_pxds_and_small_pairs_only(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            self.build_catalog(root / "db.sqlite3", [
                ("PXD000001", "P1", "P2"), ("PXD000002", "P2", "P1"),
                ("PXD000001", "P3", "P4"),
            ])
            small = {"P1": "M" * 500, "P2": "K" * 600}
            large = {"P3": "M" * 700, "P4": "K" * 700}
            self.write_fasta(root / "store", "PXD000001", {**small, **large})
            self.write_fasta(root / "store", "PXD000002", small)
            commands, matches = self.run_builder(root, "--total-residues-below", "1200")
            self.assertEqual(len(commands), 1)
            by_pair = {(m["pxd"], m["uniprot_a"], m["uniprot_b"]): m for m in matches}
            self.assertEqual(by_pair[("PXD000001", "P1", "P2")]["job_name"], by_pair[("PXD000002", "P1", "P2")]["job_name"])
            self.assertEqual(by_pair[("PXD000001", "P1", "P2")]["command_line"], "1")
            self.assertEqual(by_pair[("PXD000002", "P1", "P2")]["command_line"], "1")
            self.assertEqual(by_pair[("PXD000001", "P1", "P2")]["total_residues"], "1100")
            self.assertEqual(by_pair[("PXD000001", "P3", "P4")]["status"], "too_large")
            self.assertEqual(by_pair[("PXD000001", "P3", "P4")]["command_line"], "")

    def test_already_promoted_pair_is_not_queued_again(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            self.build_catalog(root / "db.sqlite3", [("PXD000002", "P1", "P2")])
            self.write_fasta(root / "store", "PXD000002", {"P1": "MKV", "P2": "LLL"})
            promoted = root / "store" / "PXD000001" / "af3_predictions" / "job"
            promoted.mkdir(parents=True)
            (promoted / "pair.json").write_text(json.dumps({"protein_a": "P2", "protein_b": "P1"}))
            (promoted / "model.cif").write_text("data_")
            commands, matches = self.run_builder(root)
            self.assertEqual(commands, [])
            self.assertEqual(matches[0]["status"], "already_predicted")

    def test_completed_model_in_another_job_root_is_not_queued(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            self.build_catalog(root / "db.sqlite3", [("PXD000001", "P1", "P2")])
            self.write_fasta(root / "store", "PXD000001", {"P1": "MKV", "P2": "LLL"})
            previous = root / "previous"
            previous.mkdir()
            model_dir = previous / "job" / "job"
            model_dir.mkdir(parents=True)
            (model_dir / "job_model.cif").write_text("data_")
            (previous / "manifest.tsv").write_text(
                "protein_a\tprotein_b\tjob_name\tjson_path\n"
                f"P2\tP1\tjob\t{previous / 'job.json'}\n"
            )
            commands, matches = self.run_builder(root, "--prediction-dir", str(previous))
            self.assertEqual(commands, [])
            self.assertEqual(matches[0]["status"], "already_predicted")

    def test_complex_portal_filter_uses_index_and_preserves_ambiguity(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            self.build_catalog(root / "db.sqlite3", [
                ("PXD000001", "P1", "P2"), ("PXD000002", "P3", "P4"),
            ])
            with sqlite3.connect(root / "db.sqlite3") as connection:
                connection.executescript("""
                    CREATE TABLE crosslink_match_ppi (
                        crosslink_match_id INTEGER, accession_a TEXT, accession_b TEXT,
                        peptide_a TEXT, peptide_b TEXT, positions_a TEXT, positions_b TEXT,
                        is_ambiguous INTEGER);
                    CREATE TABLE ppi (accession_a TEXT, accession_b TEXT, complex_portal_complex_count INTEGER);
                    INSERT INTO crosslink_match_ppi VALUES (1, 'P1', 'P2', 'AAAK', 'BBBK', '1-4', '2-5', 1);
                    INSERT INTO crosslink_match_ppi VALUES (2, 'P3', 'P4', 'CCCK', 'DDDK', '1-4', '2-5', 0);
                    INSERT INTO ppi VALUES ('P1', 'P2', 1), ('P3', 'P4', 0);
                """)
            self.write_fasta(root / "store", "PXD000001", {"P1": "MKV", "P2": "LLL"})
            commands, matches = self.run_builder(root, "--complex-portal-only", "--expand-ambiguous")
            self.assertEqual(len(commands), 1)
            self.assertEqual(len(matches), 1)
            self.assertEqual((matches[0]["uniprot_a"], matches[0]["uniprot_b"]), ("P1", "P2"))
            self.assertEqual(matches[0]["positions_b"], "2-5")
            self.assertEqual(matches[0]["ambiguous"], "True")

    def test_preferred_exact_accession_sequences_resolve_isoform_only_fasta(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            self.build_catalog(root / "db.sqlite3", [("PXD000001", "P1", "P2")])
            self.write_fasta(root / "store", "PXD000001", {"P1-2": "MKV", "P2": "LLL"})
            preferred = root / "canonical.fasta"
            preferred.write_text(">P1\nAAAA\n>P2\nKKKKK\n")
            commands, matches = self.run_builder(root, "--sequence-fasta", str(preferred))
            self.assertEqual(len(commands), 1)
            self.assertEqual(matches[0]["total_residues"], "9")
            job_json = next((root / "out" / "pairs").glob("*.json"))
            data = json.loads(job_json.read_text())
            self.assertEqual(data["sequences"][0]["protein"]["sequence"], "AAAA")


if __name__ == "__main__":
    unittest.main()
