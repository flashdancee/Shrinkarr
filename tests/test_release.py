from pathlib import Path
import runpy
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
script = runpy.run_path(str(ROOT / ".github/scripts/release_notes.py"))
notes_for = script["notes_for"]
ENTRY = "## v1.2.2 — 2026-12-21\n\n### Changed\n\n- Faster checks.\n"


class ReleaseNotesTests(unittest.TestCase):
    def test_only_requested_section(self):
        log = "## Unreleased\nNext\n" + ENTRY + "\n## v1.2.1 — 2026-12-20\nPrevious\n"
        self.assertEqual(notes_for("v1.2.2", "1.2.2", log), "### Changed\n\n- Faster checks.")

    def test_prerelease_has_its_own_notes(self):
        tag = "v1.2.2-rc.1"
        log = ENTRY + ENTRY.replace("v1.2.2", tag).replace("Faster checks.", "Candidate.")
        self.assertEqual(notes_for(tag, "1.2.2", log), "### Changed\n\n- Candidate.")

    def test_reject_wrong_version_bad_tag_and_invalid_notes(self):
        for tag, version, log in [
            ("v1.2.2", "1.2.1", ENTRY), ("v1.2.2-", "1.2.2", ENTRY),
            ("v1.2.2", "1.2.2", ENTRY.replace("v1.2.2", "v1.2.20")),
            ("v1.2.2", "1.2.2", ENTRY * 2), ("v1.2.2", "1.2.2", ENTRY.splitlines()[0]),
            ("v1.2.2", "1.2.2", "## v1.2.2\nMissing date"),
        ]:
            with self.subTest(tag=tag, version=version, log=log), self.assertRaises(ValueError):
                notes_for(tag, version, log)

    def test_release_checks_compose_versions_without_importing_application(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            (root / "pool.py").write_text("SOFTWARE='1.2.2'\nraise RuntimeError()")
            (root / "CHANGELOG.md").write_text(ENTRY)
            (root / "README.md").write_text("export JT_TAG=v1.2.2")
            guide = root / "docs/guide.md"
            guide.write_text("JT_TAG=v1.1.2")
            with self.assertRaisesRegex(ValueError, "docs/guide"):
                script["render"]("v1.2.2", root)
            guide.write_text("JT_TAG=v1.2.2")
            notes = script["render"]("v1.2.2", root)
            self.assertIn("Faster checks.", notes)
            self.assertIn("ghcr.io/flashdancee/shrinkarr:v1.2.2", notes)
