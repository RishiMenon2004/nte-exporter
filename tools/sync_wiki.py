"""Build GitHub Wiki pages from docs/*.md; docs/README.md becomes the home page."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS_DIR = ROOT / "docs"

# Maps docs/<filename> -> GitHub Wiki page slug (filename without .md).
DOC_PAGES: dict[str, str] = {
    "README.md": "Home",
    "export-format.md": "Export-Format",
    "direct-import.md": "Direct-Import",
    "development.md": "Development",
    "architecture.md": "Architecture",
    "gui.md": "Desktop-GUI",
    "mapping-updates.md": "Mapping-Updates",
    "packaging.md": "Packaging",
    "capture-diagnostics.md": "Capture-Diagnostics",
    "packet-format.md": "Packet-Format",
    "limitations.md": "Limitations",
    "install.md": "Installation",
    "cli.md": "Command-Line-Usage",
}

SIDEBAR = """### NTE History Exporter

- [Home](Home)

#### Build a tracker
- [Export format](Export-Format)
- [Direct import](Direct-Import)

#### Work on the exporter
- [Development](Development)
- [Architecture](Architecture)
- [Desktop GUI](Desktop-GUI)
- [Mapping updates](Mapping-Updates)
- [Building and releasing](Packaging)

#### Fix decoding
- [Debugging captures](Capture-Diagnostics)
- [Packet format](Packet-Format)
- [Limitations](Limitations)

#### Use the exporter
- [Installation](Installation)
- [Command line](Command-Line-Usage)
"""

LINK_RE = re.compile(r"(!?\[[^\]]*\]\()([^)]+)(\))")
IMG_SRC_RE = re.compile(r'(<img\b[^>]*\bsrc=")([^"]+)(")')


def rewrite_target(target: str, *, repo: str, branch: str) -> str:
    """Turn a link relative to docs/ into one that works from the wiki."""
    if target.startswith(("http://", "https://", "mailto:", "#")):
        return target

    path_part, sep, fragment = target.partition("#")
    suffix = f"#{fragment}" if sep else ""

    if path_part in DOC_PAGES:
        return f"{DOC_PAGES[path_part]}{suffix}"
    if path_part.startswith("images/"):
        return f"https://raw.githubusercontent.com/{repo}/{branch}/docs/{path_part}"
    if path_part.startswith("../"):
        return f"https://github.com/{repo}/blob/{branch}/{path_part[3:]}{suffix}"
    return target


def rewrite_markdown(text: str, *, repo: str, branch: str) -> str:
    # The wiki shows the page name as a title, so drop the page's own.
    text = re.sub(r"\A# .*\n+", "", text)
    for pattern in (LINK_RE, IMG_SRC_RE):
        text = pattern.sub(
            lambda m: f"{m.group(1)}{rewrite_target(m.group(2), repo=repo, branch=branch)}{m.group(3)}",
            text,
        )
    return text


def build_wiki(output_dir: Path, *, repo: str, branch: str = "main") -> list[Path]:
    unlisted = {path.name for path in DOCS_DIR.glob("*.md")} - DOC_PAGES.keys()
    if unlisted:
        raise SystemExit(f"Add these pages to DOC_PAGES and SIDEBAR: {', '.join(sorted(unlisted))}")

    output_dir.mkdir(parents=True, exist_ok=True)
    pages = {"_Sidebar": SIDEBAR}
    for doc_name, wiki_slug in DOC_PAGES.items():
        source = (DOCS_DIR / doc_name).read_text(encoding="utf-8")
        pages[wiki_slug] = rewrite_markdown(source, repo=repo, branch=branch)

    written = []
    for wiki_slug, text in pages.items():
        dest = output_dir / f"{wiki_slug}.md"
        dest.write_text(text, encoding="utf-8")
        written.append(dest)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate GitHub Wiki pages from docs/.")
    parser.add_argument("--output", type=Path, required=True, help="Directory to write wiki markdown files into.")
    parser.add_argument("--repo", default="RishiMenon2004/nte-exporter", help="GitHub owner/repo for raw/blob links.")
    parser.add_argument("--branch", default="main", help="Branch name for raw/blob links.")
    args = parser.parse_args(argv)

    written = build_wiki(args.output, repo=args.repo, branch=args.branch)
    print(f"Wrote {len(written)} wiki pages to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
