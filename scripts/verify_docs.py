"""Check local Markdown and HTML links offline, in sources and in a release."""

import argparse
import os
import re
from collections import Counter
from functools import lru_cache
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
LATE = {"VERIFICATION.md", "results.json", "SHA256SUMS", "Samgai-source.zip"}
DIAGRAM = {"diagram", "question", "interrupt", "language", "publish", "top"}


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = Counter()
        self.links = []

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if not value:
                continue
            if key == "id" or (tag == "a" and key == "name"):
                self.ids[value] += 1
            elif key in {"href", "src"}:
                self.links.append((self.getpos()[0], value))
            elif key in {"aria-labelledby", "aria-describedby", "aria-controls", "for"}:
                self.links.extend(
                    (self.getpos()[0], "#" + ref) for ref in value.split()
                )


def read_page(path):
    page = Page()
    text = path.read_text("utf8")
    if path.suffix.lower() == ".md":
        # Preserve line numbers while excluding examples and inline code.
        text = re.sub(
            r"(?ms)^ {0,3}(\x60{3,}|~{3,})[^\n]*\n.*?^ {0,3}\1[ \t]*$",
            lambda m: "\n" * m[0].count("\n"),
            text,
        )
        text = re.sub(r"\x60+[^\x60\n]*\x60+", "", text)
        for number, line in enumerate(text.splitlines(), 1):
            for match in re.finditer(
                r"(?:\]\(\s*|^ {0,3}\[[^\]]+\]:\s*)(?:<([^>]+)>|([^\s)]+))",
                line,
            ):
                page.links.append((number, unescape(match[1] or match[2])))
            heading = re.match(r"^ {0,3}#{1,6}\s+(.+?)\s*#*\s*$", line)
            if heading:
                slug = re.sub(r"[^\w -]", "", heading[1].lower()).replace(" ", "-")
                key = slug
                index = 0
                while key in page.ids:
                    index += 1
                    key = f"{slug}-{index}"
                page.ids[key] += 1
    page.feed(text)
    page.close()
    return page


def verify(release, allow_pending=False):
    docs = ROOT / "docs"
    release = release.resolve()
    errors = []
    pending = set()
    pages = lru_cache(None)(read_page)
    counts = Counter()
    for label, directory, root in (("docs", docs, ROOT), ("release", release, release)):
        documents = sorted(
            p
            for p in directory.rglob("*")
            if p.suffix.lower() in {".md", ".html"} and p.is_file()
        )
        for name in ("ARCHITECTURE.md", "architecture.html", "START-HERE.md"):
            if directory / name not in documents:
                errors.append(f"{label}/{name} missing")
        for path in documents:
            where = f"{label}/{path.relative_to(directory)}"
            page = pages(path)
            duplicates = [key for key, count in page.ids.items() if count > 1]
            if duplicates:
                errors.append(f"{where} duplicate IDs {duplicates}")
            if path == directory / "architecture.html":
                missing = DIAGRAM - {
                    link[1:] for _, link in page.links if link.startswith("#")
                }
                if missing:
                    errors.append(f"{where} missing diagram links {sorted(missing)}")
            for number, url in page.links:
                parsed = urlsplit(url)
                if parsed.scheme in {
                    "https",
                    "http",
                    "mailto",
                    "data",
                } or url.startswith("//"):
                    continue
                counts[label] += 1
                origin = f"{where}:{number} {url}"
                rel = unquote(parsed.path)
                if parsed.scheme or rel.startswith("/") or "\\" in rel:
                    errors.append(f"{origin} non-portable")
                    continue
                target = Path(os.path.abspath(path.parent / rel)) if rel else path
                boundary = root
                # The source templates refer to four files generated only in a release.
                if path.parent == docs and rel in LATE:
                    target, boundary = release / rel, release
                if not target.is_relative_to(
                    boundary
                ) or not target.resolve().is_relative_to(boundary):
                    errors.append(f"{origin} outside {label}")
                    continue
                if (
                    not target.exists()
                    and target.parent == release
                    and target.name in LATE
                    and allow_pending
                ):
                    pending.add(target.name)
                    continue
                if not target.exists() or (
                    target.is_file() and target.stat().st_size == 0
                ):
                    errors.append(f"{origin} missing or empty")
                    continue
                # Case-insensitive macOS can mask broken links on other filesystems.
                cursor = boundary
                for part in target.relative_to(boundary).parts:
                    if part not in os.listdir(cursor):
                        errors.append(f"{origin} wrong filename case")
                        break
                    cursor /= part
                if parsed.fragment:
                    counts["anchors"] += 1
                    if (
                        not target.is_file()
                        or unquote(parsed.fragment) not in pages(target).ids
                    ):
                        errors.append(f"{origin} unknown anchor")
                if label == "release" and target.is_relative_to(release / "code"):
                    original = ROOT / target.relative_to(release / "code").with_suffix(
                        ""
                    )
                    if (
                        target.suffix != ".txt"
                        or not original.is_file()
                        or target.read_bytes() != original.read_bytes()
                    ):
                        errors.append(f"{origin} stale source copy")
                    counts["copies"] += 1
    if not counts["copies"]:
        errors.append("No linked source copies in release/code")
    print("Local references", dict(counts))
    if pending:
        print("Pending release artifacts", ", ".join(sorted(pending)))
    if errors:
        raise ValueError("\n".join(errors))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, default=ROOT / "dist/release")
    parser.add_argument(
        "--allow-pending",
        action="store_true",
        help="During staging only, permit missing " + ", ".join(sorted(LATE)),
    )
    args = parser.parse_args()
    try:
        verify(args.release, args.allow_pending)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
