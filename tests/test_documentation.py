import argparse
import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

import main as cli

DOCUMENTS = [REPO_ROOT / "README.md", *sorted((REPO_ROOT / "documents").glob("**/*.md"))]
LINK = re.compile(r"\]\(([^)\s]+)\)")


def cli_flags():
    captured = {}

    def capture(self, *args, **kwargs):
        captured["parser"] = self
        raise SystemExit

    original = argparse.ArgumentParser.parse_args
    argparse.ArgumentParser.parse_args = capture
    try:
        cli.main()
    except SystemExit:
        pass
    finally:
        argparse.ArgumentParser.parse_args = original
    return sorted(
        option
        for action in captured["parser"]._actions
        for option in action.option_strings
        if option.startswith("--") and option != "--help"
    )


class DocumentationTests(unittest.TestCase):
    def test_every_cli_flag_is_in_the_readme(self):
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        missing = [flag for flag in cli_flags() if f"`{flag}" not in readme]
        self.assertEqual(missing, [])

    def test_relative_markdown_links_resolve(self):
        broken = []
        for document in DOCUMENTS:
            for target in LINK.findall(document.read_text(encoding="utf-8")):
                if re.match(r"[a-z]+:", target) or target.startswith("#"):
                    continue
                path = target.split("#", 1)[0]
                if not (document.parent / path).exists():
                    broken.append(f"{document.relative_to(REPO_ROOT)} -> {target}")
        self.assertEqual(broken, [])


if __name__ == "__main__":
    unittest.main()
