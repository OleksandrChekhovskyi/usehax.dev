#!/usr/bin/env python3
"""Render a hax release's man pages as the site's manual under man/.

    tools/make-man.py              -> re-render the release pinned in tools/hax-version
    tools/make-man.py 0.8.0        -> render 0.8.0, then pin it
    tools/make-man.py --build DIR  -> render a hax build directory (e.g. ../hax/build) to
                                      preview unreleased docs; not for committing

A release renders from its source tarball, checked against the release's SHA256SUMS and built
with meson as usual: the pages are whatever that build's `man` target produces, so the site
says exactly what that release's `man hax` does. This script only turns their roff into HTML. It
understands the small roff vocabulary hax's pages use and fails on anything else, so a release
that starts emitting something new breaks the render instead of publishing a garbled page.

The script owns man/: it rewrites every page and deletes HTML files it did not write. It also
owns the home page's release-specific markup, between each "begin release NAME" and "end release
NAME" comment pair: the version link in the navigation and the binary downloads in the hero. So
the version shown and downloaded there is always the one the manual documents, and a release
missing one of the linked binaries fails the render.
Requires python3 and what configuring a hax build needs: meson, ninja, a C compiler, and the
libcurl and jansson headers.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import io
import json
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, NamedTuple

ROOT: Final = Path(__file__).resolve().parent.parent
OUT: Final = ROOT / "man"
PIN: Final = ROOT / "tools" / "hax-version"
HOME: Final = ROOT / "index.html"
SITE: Final = "https://usehax.dev"
REPO: Final = "https://github.com/OleksandrChekhovskyi/hax"

# The prebuilt archives the home page links to, as named in a release's assets.
BINARIES: Final = (
    ("linux-x86_64", "Linux x86_64"),
    ("linux-aarch64", "Linux aarch64"),
    ("macos-arm64", "macOS arm64"),
)

# Release candidates are GitHub prereleases; the site documents what `releases/latest` ships.
VERSION_RE: Final = re.compile(r"\d+\.\d+\.\d+")


class ManError(Exception):
    pass


# --- inline ---

FONTS: Final = {"B": "b", "I": "i"}
NAMED_CHARS: Final = {"aq": "'", "ga": "`", "ti": "~", "ha": "^", "bu": "•"}
# roff never breaks a line at \-, which md2man writes for hyphens in code and option dashes, but
# a browser breaks after any hyphen. A decoded \- is held as this stand-in until escaping.
UNBREAKABLE_HYPHEN: Final = "\ue000"
UNBREAKABLE_RUN_RE: Final = re.compile("\ue000+(?:&[a-z]+;|.)?")
SHORT_ESCAPES: Final = {"-": UNBREAKABLE_HYPHEN, "e": "\\", "%": "", "&": ""}
XREF_RE: Final = re.compile(r"\\fB\\%([a-z][a-z-]*)\\fP\((\d)\)")
URL_RE: Final = re.compile(r"(?:https?|mailto):[^\s<>]*[^\s<>.,;:!?)]")
BREAK: Final = "\n"  # stands in for .br inside collected text


def escape_text(text: str) -> str:
    """Escape decoded text, keeping each run of unbreakable hyphens on one line with the
    character after it, where a browser would otherwise break."""

    def keep(match: re.Match[str]) -> str:
        return '<span class="nobr">' + match.group().replace(UNBREAKABLE_HYPHEN, "-") + "</span>"

    return UNBREAKABLE_RUN_RE.sub(keep, html.escape(text, quote=False))


def linkify(text: str) -> str:
    out = []
    pos = 0
    for match in URL_RE.finditer(text):
        href = html.escape(match.group().replace(UNBREAKABLE_HYPHEN, "-"))
        link = f'<a href="{href}">{escape_text(match.group())}</a>'
        out += [escape_text(text[pos : match.start()]), link]
        pos = match.end()
    out.append(escape_text(text[pos:]))
    return "".join(out)


def render_inline(text: str, pages: Collection[str]) -> str:
    """Render font switches and escapes as HTML. md2man sets code in bold and links in roman,
    so only roman text is searched for URLs; a URL in bold is an example value."""
    out: list[str] = []
    font: str | None = None
    run: list[str] = []  # decoded text since the last font switch

    def flush() -> None:
        chunk = "".join(run)
        run.clear()
        out.append(escape_text(chunk) if font else linkify(chunk))

    i = 0
    while i < len(text):
        if (xref := XREF_RE.match(text, i)) is not None:
            name, section = xref.groups()
            if f"{name}.{section}" not in pages:
                raise ManError(f"reference to {name}({section}), which is not rendered")
            flush()
            out.append(f'<a href="{name}.{section}.html"><b>{name}</b>({section})</a>')
            i = xref.end()
            continue
        if text[i] == BREAK:
            flush()
            out.append("<br>")
            i += 1
            continue
        if text[i] != "\\":
            run.append(text[i])
            i += 1
            continue

        code = text[i + 1 : i + 2]
        if code == "f":
            switch = text[i + 2 : i + 3]
            flush()
            if switch in FONTS:
                # roff's \fP restores only the previous font, so nested fonts would not unwind.
                if font:
                    raise ManError("nested font switch")
                font = FONTS[switch]
                out.append(f"<{font}>")
            elif switch == "P" and font:
                out.append(f"</{font}>")
                font = None
            else:
                raise ManError(f"unsupported font switch \\f{switch}")
            i += 3
        elif code == "(":
            name = text[i + 2 : i + 4]
            if name not in NAMED_CHARS:
                raise ManError(f"unsupported character \\({name}")
            run.append(NAMED_CHARS[name])
            i += 4
        elif code == "[":
            end = text.find("]", i)
            name = text[i + 2 : end] if end > 0 else ""
            if not re.fullmatch(r"u[0-9A-F]{4,6}", name):
                raise ManError(f"unsupported character \\[{name}]")
            run.append(chr(int(name[1:], 16)))
            i = end + 1
        elif code in SHORT_ESCAPES:
            run.append(SHORT_ESCAPES[code])
            i += 2
        else:
            raise ManError(f"unsupported escape \\{code}")
    flush()
    if font:
        raise ManError("font left switched on")
    return "".join(out)


def plain_text(rendered: str) -> str:
    return html.unescape(re.sub(r"<[^>]*>", "", rendered))


# --- blocks ---


@dataclass
class List:
    tag: str  # "dl", "ul", or "ol"
    tag_width: int = 0  # .TP indent, in columns
    start: int = 1
    compact: bool = False
    items: list[str] = field(default_factory=list)


class Page(NamedTuple):
    name: str
    section: str
    summary: str
    version: str
    date: str
    body: str

    @property
    def filename(self) -> str:
        return f"{self.name}.{self.section}.html"

    @property
    def ref(self) -> str:
        return f"{self.name}({self.section})"


class Document:
    """Converts one page's roff to HTML. Text lines collect until the next request, which ends
    them as a paragraph, list item, or definition according to the request that began them."""

    def __init__(self, path: Path, pages: Collection[str]) -> None:
        self.path = path
        self.pages = pages
        self.lines = path.read_text(encoding="utf-8").splitlines()
        self.index = 0
        self.title: list[str] = []
        self.summary = ""
        self.section = ""
        self.out: list[str] = []
        self.ids: set[str] = set()
        self.text = ""
        self.text_role: str | None = None  # "p", "dt", "dd", or "li"
        self.text_line = 0
        self.list: List | None = None
        self.pending_dt = ""

    def error(self, message: str, line: int | None = None) -> ManError:
        return ManError(f"{self.path}:{line or self.index}: {message}")

    def next_line(self) -> str:
        if self.index == len(self.lines):
            raise self.error("unexpected end of page")
        self.index += 1
        return self.lines[self.index - 1]

    def convert(self) -> Page:
        while self.index < len(self.lines):
            line = self.next_line()
            if line.startswith("."):
                request, _, args = line[1:].partition(" ")
                self.request(request, args)
            elif line.strip():
                self.add_text(line)
        self.end_block()
        if self.section:
            self.out.append("</section>")
        if len(self.title) != 5 or not self.summary:
            raise self.error("no .TH title or NAME section")
        name, section = self.path.name.rsplit(".", 1)
        version = self.title[3].removeprefix("hax ")
        return Page(name, section, self.summary, version, self.title[2], "\n".join(self.out))

    def request(self, request: str, args: str) -> None:
        if request == "TH":
            self.title = shlex.split(args)
        elif request in ("nr", "ds", "nh", "ad"):
            pass  # hyphenation and adjustment; the browser breaks lines itself
        elif request in ("SH", "SS"):
            self.heading(request, args or self.next_line())
        elif request == "PP":
            self.end_block()
            self.text_role = "p"
        elif request == "TP":
            self.tagged_paragraph(args)
        elif request == "IP":
            self.list_item(args)
        elif request == "PD":
            if args == "0":
                if self.list is None:
                    raise self.error(".PD 0 outside a list")
                self.list.compact = True
            elif args:
                raise self.error(f"unsupported .PD {args}")
        elif request == "br":
            if self.text_role is None:
                raise self.error(".br outside text")
            self.text += BREAK
        elif request == "RS":
            self.code_block()
        else:
            raise self.error(f"unsupported request .{request}")

    def add_text(self, line: str) -> None:
        if self.text_role is None:
            self.end_block()
            self.text_role = "p"
        if not self.text:
            self.text_line = self.index
        elif not self.text.endswith(BREAK):
            self.text += " "
        self.text += line.strip()

    def heading(self, request: str, text: str) -> None:
        self.end_block()
        rendered = self.inline(text, self.index)
        title = plain_text(rendered)
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
        anchor = slug
        suffix = 2
        while anchor in self.ids:
            anchor = f"{slug}-{suffix}"
            suffix += 1
        self.ids.add(anchor)
        if request == "SH":
            if self.section:
                self.out.append("</section>")
            self.section = title
            self.out += ["<section>", f'<h2 id="{anchor}"><a href="#{anchor}">{rendered}</a></h2>']
        else:
            self.out.append(f'<h3 id="{anchor}"><a href="#{anchor}">{rendered}</a></h3>')

    def tagged_paragraph(self, args: str) -> None:
        match = re.fullmatch(r"(\d+)n", args)
        if match is None:
            raise self.error(f"unsupported .TP {args}")
        tag_width = int(match.group(1))
        self.end_text()
        if self.list is None or self.list.tag != "dl" or self.list.tag_width != tag_width:
            self.end_block()
            self.list = List("dl", tag_width=tag_width)
        tag = self.next_line()
        if tag.startswith("."):
            raise self.error(".TP without a tag line")
        self.text_role = "dt"
        self.add_text(tag)
        self.end_text()
        self.text_role = "dd"

    def list_item(self, args: str) -> None:
        marker, _, _ = args.partition(" ")
        if marker == "\\(bu":
            tag, start = "ul", 1
        elif (match := re.fullmatch(r"(\d+)\.", marker)) is not None:
            tag, start = "ol", int(match.group(1))
        else:
            raise self.error(f"unsupported .IP {args}")
        self.end_text()
        if self.list is None or self.list.tag != tag:
            self.end_block()
            self.list = List(tag, start=start)
        self.text_role = "li"

    def code_block(self) -> None:
        self.end_block()
        start = self.index
        if self.next_line() != ".EX":
            raise self.error(".RS not followed by .EX")
        body = []
        while (line := self.next_line()) != ".EE":
            body.append(html.escape(plain_text(self.inline(line, self.index)), quote=False))
        if self.next_line() != ".RE":
            raise self.error(".EE not followed by .RE", start)
        self.out.append("<pre>" + "\n".join(body) + "</pre>")

    def inline(self, text: str, line: int) -> str:
        try:
            return render_inline(text, self.pages)
        except ManError as error:
            raise self.error(str(error), line) from None

    def end_text(self) -> None:
        role, text = self.text_role, self.text.strip()
        self.text_role, self.text = None, ""
        if not text:
            if role in ("dt", "dd"):
                raise self.error(f"empty {role}", self.text_line)
            return
        rendered = self.inline(text, self.text_line)
        if role == "p":
            self.out.append(f"<p>{rendered}</p>")
            if self.section == "NAME" and not self.summary:
                _, _, self.summary = plain_text(rendered).partition(" - ")
        elif role == "dt":
            # roff sets the text beside a tag only when the tag leaves a space before the
            # indent; a longer tag takes a line of its own.
            assert self.list is not None
            wide = len(plain_text(rendered)) + 1 > self.list.tag_width
            attrs = ' class="wide"' if wide else ""
            self.pending_dt = f"<dt{attrs}>{rendered}</dt>"
        elif role == "dd":
            assert self.list is not None
            self.list.items.append(f"<div>{self.pending_dt}<dd>{rendered}</dd></div>")
            self.pending_dt = ""
        elif role == "li":
            assert self.list is not None
            self.list.items.append(f"<li>{rendered}</li>")

    def end_block(self) -> None:
        self.end_text()
        if self.list is None:
            return
        attrs = ' class="compact"' if self.list.compact else ""
        if self.list.tag == "dl":
            attrs += f' style="--tag-width: {self.list.tag_width}ch"'
        elif self.list.tag == "ol" and self.list.start != 1:
            attrs += f' start="{self.list.start}"'
        self.out += [f"<{self.list.tag}{attrs}>", *self.list.items, f"</{self.list.tag}>"]
        self.list = None


# --- site ---


def document(
    title: str,
    description: str,
    filename: str,
    head: tuple[str, str, str],
    body: str,
    foot: tuple[str, str, str],
) -> str:
    def bar(cls: str, cells: tuple[str, str, str]) -> str:
        return f'<div class="{cls}">' + "".join(f"<span>{cell}</span>" for cell in cells) + "</div>"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark light">
<title>{html.escape(title)}</title>
<meta name="description" content="{html.escape(description)}">
<link rel="canonical" href="{SITE}/man/{filename}">
<link rel="icon" type="image/svg+xml" href="../favicon.svg">
<link rel="preload" href="../fonts/source-code-pro-latin.woff2" as="font" type="font/woff2"
      crossorigin>
<link rel="stylesheet" href="../style.css">
<link rel="stylesheet" href="../man.css">
</head>
<body>

<header>{bar("man-bar", head)}</header>

<main class="man-page">
{body}
</main>

<footer>
  {bar("man-bar", foot)}
  <p><a href="../">usehax.dev</a> · <a href="{REPO}">GitHub</a></p>
</footer>

</body>
</html>
"""


def render_page(page: Page) -> str:
    ref = html.escape(page.ref.upper())
    return document(
        title=f"{page.ref} — {page.summary}",
        description=f"{page.ref}: {page.summary}. Manual page for hax {page.version}.",
        filename=page.filename,
        head=(ref, '<a href="./">hax manual</a>', ref),
        body=page.body,
        foot=(f"hax {html.escape(page.version)}", html.escape(page.date), ref),
    )


def render_index(pages: list[Page]) -> str:
    version, date = pages[0].version, pages[0].date
    released = f", released {date}" if date else ""
    tag_width = max(len(page.ref) for page in pages) + 2
    items = "\n".join(
        f'<div><dt><a href="{page.filename}"><b>{page.name}</b>({page.section})</a></dt>'
        f"<dd>{html.escape(page.summary)}</dd></div>"
        for page in pages
    )
    body = f"""<section>
<h2 id="description"><a href="#description">DESCRIPTION</a></h2>
<p>The manual for hax {html.escape(version)}{released}. Installed with a package manager or
from source, hax brings the same pages to your terminal: <b>man hax</b>.</p>
</section>
<section>
<h2 id="pages"><a href="#pages">PAGES</a></h2>
<dl class="compact" style="--tag-width: {tag_width}ch">
{items}
</dl>
</section>"""
    return document(
        title=f"hax manual — hax {version}",
        description=f"Manual pages for hax {version}, a minimalist, terminal-native coding agent.",
        filename="",
        head=("HAX", "hax manual", f"hax {html.escape(version)}"),
        body=body,
        foot=(f"hax {html.escape(version)}", html.escape(date), "HAX"),
    )


def render(paths: list[Path]) -> str:
    """Write the site's manual from the roff pages at `paths`; return their version."""
    names = {path.name for path in paths}
    pages = [Document(path, names).convert() for path in paths]
    # The order a man index lists pages in: by section, then by name.
    pages.sort(key=lambda page: (page.section, page.name))
    versions = {page.version for page in pages}
    if len(versions) != 1:
        raise ManError(f"pages disagree on the version: {sorted(versions)}")
    OUT.mkdir(exist_ok=True)
    written = {"index.html"}
    for page in pages:
        (OUT / page.filename).write_text(render_page(page), encoding="utf-8")
        written.add(page.filename)
    (OUT / "index.html").write_text(render_index(pages), encoding="utf-8")
    for stale in OUT.glob("*.html"):
        if stale.name not in written:
            stale.unlink()
    return versions.pop()


def release_blocks(version: str) -> dict[str, str]:
    """The home page's markup for a release, keyed by the name of the comments around it."""
    base = f"{REPO}/releases/download/v{version}/hax-{version}"
    links = " ·\n".join(
        f'            <a class="nobr" href="{base}-{platform}.tar.gz">{label}</a>'
        for platform, label in BINARIES
    )
    return {
        "link": (
            f'  <a href="{REPO}/releases/tag/v{version}"\n     title="Release notes">v{version}</a>'
        ),
        "downloads": f"          <p>Download\n{links}</p>",
    }


def replace_block(home: str, name: str, block: str) -> str:
    pattern = re.compile(
        rf"(<!-- begin release {name}: [^\n]*-->\n).*?(\n *<!-- end release {name} -->)", re.DOTALL
    )
    stamped, count = pattern.subn(lambda m: m.group(1) + block + m.group(2), home)
    if count != 1:
        raise ManError(f"{HOME.name} needs exactly one 'release {name}' comment pair")
    return stamped


def stamp_home(version: str) -> None:
    home = HOME.read_text(encoding="utf-8")
    for name, block in release_blocks(version).items():
        home = replace_block(home, name, block)
    HOME.write_text(home, encoding="utf-8")


# --- release ---


def fetch(url: str) -> bytes:
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            return response.read()
    except OSError as error:
        raise ManError(f"{url}: {error}") from None


def meson(*args: str) -> str:
    """Run meson; return its stdout, or fail with its output."""
    try:
        result = subprocess.run(["meson", *args], check=False, capture_output=True, text=True)
    except FileNotFoundError:
        raise ManError("meson not found") from None
    if result.returncode != 0:
        raise ManError(f"meson {args[0]} failed:\n{result.stdout}{result.stderr}")
    return result.stdout


def build_pages(build_dir: Path) -> list[Path]:
    """Bring a hax build's man pages up to date; return their paths."""
    meson("compile", "-C", str(build_dir), "man")
    targets = json.loads(meson("introspect", "--targets", str(build_dir)))
    for target in targets:
        if target["name"] == "man":
            return [Path(filename) for filename in target["filename"]]
    raise ManError(f"{build_dir} has no man target")


def build_release_pages(version: str, work: Path) -> list[Path]:
    """Unpack and configure the release's source tarball in `work`; return its built pages.

    Also fails unless the release ships every binary the home page links to."""
    tarball_name = f"hax-{version}.tar.xz"
    base = f"{REPO}/releases/download/v{version}"
    sums = fetch(f"{base}/SHA256SUMS").decode()
    listed = {
        fields[1]: fields[0] for fields in map(str.split, sums.splitlines()) if len(fields) == 2
    }
    for platform, _ in BINARIES:
        if f"hax-{version}-{platform}.tar.gz" not in listed:
            raise ManError(f"SHA256SUMS lists no hax-{version}-{platform}.tar.gz")
    expected = listed.get(tarball_name)
    if expected is None:
        raise ManError(f"SHA256SUMS lists no {tarball_name}")
    tarball = fetch(f"{base}/{tarball_name}")
    if hashlib.sha256(tarball).hexdigest() != expected:
        raise ManError(f"{tarball_name} does not match SHA256SUMS")
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:xz") as archive:
        archive.extractall(work, filter="data")

    build_dir = work / "build"
    meson("setup", str(build_dir), str(work / f"hax-{version}"))
    return build_pages(build_dir)


def main() -> int:
    parser = argparse.ArgumentParser(description="Render hax's man pages as the site's manual.")
    parser.add_argument("version", nargs="?", help="render this release, then pin it")
    parser.add_argument(
        "--build",
        type=Path,
        metavar="DIR",
        help="render the hax build directory DIR instead of a release",
    )
    args = parser.parse_args()
    if args.version and args.build:
        parser.error("a version and --build are exclusive")

    try:
        if args.build:
            version = render(build_pages(args.build))
            print(f"make-man: rendered {args.build} ({version}); not for committing")
            return 0
        version = args.version or PIN.read_text(encoding="utf-8").strip()
        if not VERSION_RE.fullmatch(version):
            raise ManError(f"{version} is not a stable release version")
        with tempfile.TemporaryDirectory() as work:
            render(build_release_pages(version, Path(work)))
        stamp_home(version)
        PIN.write_text(version + "\n", encoding="utf-8")
    except ManError as error:
        print(f"make-man: {error}", file=sys.stderr)
        return 1
    print(f"make-man: rendered hax {version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
