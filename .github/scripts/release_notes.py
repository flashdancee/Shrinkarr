"""Validate a release tag and render its GitHub release notes without importing the app."""
import ast
from pathlib import Path
import re
import sys


def notes_for(tag, software, changelog):
    match = re.fullmatch(r"v(\d+\.\d+\.\d+)(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?", tag)
    if not match or match[1] != software:
        raise ValueError(f"Expected v{software} or its prerelease tag, received {tag!r}")
    sections = re.split(r"^##[ \t]+", changelog, flags=re.MULTILINE)[1:]
    matches = [s for s in sections if s.split(maxsplit=1)[:1] == [tag]]
    if len(matches) != 1:
        raise ValueError(f"Expected exactly one CHANGELOG.md entry for {tag}")
    heading, _, body = matches[0].partition("\n")
    if not re.fullmatch(re.escape(tag) + r" — \d{4}-\d{2}-\d{2}", heading.strip()) or not body.strip():
        raise ValueError(f"Expected dated heading and nonempty release notes for {tag}")
    return body.strip()


def render(tag, root):
    tree = ast.parse((root / "pool.py").read_text(encoding="utf-8"))
    versions = [ast.literal_eval(node.value) for node in tree.body
                if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "SOFTWARE"
                                                       for t in node.targets)]
    if len(versions) != 1:
        raise ValueError("Expected one SOFTWARE version in pool.py")
    notes = notes_for(tag, versions[0], (root / "CHANGELOG.md").read_text(encoding="utf-8"))
    if "-" not in tag:
        for path in ("README.md", "docs/guide.md"):
            pins = re.findall(r"\bJT_TAG=(v[\w.-]+)", (root / path).read_text(encoding="utf-8"))
            if set(pins) != {tag}:
                raise ValueError(f"Update the JT_TAG example in {path} to {tag}")
    repo = f"https://github.com/flashdancee/Shrinkarr/blob/{tag}"
    return f"""{notes}

### Install or upgrade

Use `ghcr.io/flashdancee/shrinkarr:{tag}` on the coordinator and workers.
For Docker Compose, set `JT_IMAGE=ghcr.io/flashdancee/shrinkarr` and `JT_TAG={tag}`.
The source archive includes the Compose files. Verify it with `sha256sum -c Shrinkarr-{tag}.tar.gz.sha256` in the directory containing both downloads.

[Docker setup]({repo}/README.md#docker-compose-on-linux) · [Upgrade and rollback]({repo}/docs/guide.md#upgrades-and-rollback) · [Full changelog]({repo}/CHANGELOG.md)"""


if __name__ == "__main__":
    try:
        print(render(sys.argv[1], Path(__file__).resolve().parents[2]))
    except ValueError as exc:
        sys.exit(str(exc))
