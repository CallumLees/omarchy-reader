"""The PDF tools: poppler's pdfinfo, pdftohtml and pdftoppm, run within bounds.

Nothing here decides anything about a book. It starts the programs, gives
back what they say as plain values, and turns their failures into the few
errors a reader can be told about.
"""

from __future__ import annotations

import html
import os
import re
import shutil
import subprocess
from collections import deque
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

from .errors import ReaderError

TOOLS = ("pdfinfo", "pdftohtml", "pdftoppm")
# How many of them run at once, and how many pages each is given to look at.
WORKERS = max(2, min(8, os.cpu_count() or 4))
_RUN = 8
# The fewest pages worth starting another program for, to take the text off.
_SHARE = 24
# What one of these programs may use before it is stopped.
CPU_SECONDS = 240
MEMORY = 1024 * 1024 * 1024
MAX_XML = 128 * 1024 * 1024
MAX_PAGES = 5000
# Coordinates and font sizes are asked for this much enlarged, because sizes
# come as whole numbers. Three is the most pdftohtml does; asked for more, it
# does three without a word.
_ZOOM = 3
# The gap that parts two words, in percent of the text size. Poppler's own 10
# cuts words in two after an odd-width "fi".
_WORD_GAP = "17"
# Letters joined into one sign, which few fonts have and no search finds.
_LIGATURES = {"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl",
              "\ufb05": "st", "\ufb06": "st"}
_LIGATURE = re.compile("[%s]" % "".join(_LIGATURES))

LOCKED = "This PDF is password-protected and can't be opened."
_DAMAGED = "This PDF is damaged and can't be opened."
_NO_PAGES = "This PDF has no pages."

_BOX = re.compile(r"^Page\s+(\d+)\s+(MediaBox|CropBox|rot|size):\s*(.*)$", re.M)
_FIELD = re.compile(r"^([A-Z][\w ]*?):[ \t]*(.*)$", re.M)
_PAGE = re.compile(r'<page number="(\d+)"[^>]*? height="([\d.]+)" width="([\d.]+)"[^>]*>(.*?)</page>', re.S)
_FONT = re.compile(r'<fontspec id="(\d+)" size="(-?[\d.]+)" family="([^"]*)" color="([^"]*)"')
_TEXT = re.compile(r'<text top="(-?[\d.]+)" left="(-?[\d.]+)" width="(-?[\d.]+)" height="(-?[\d.]+)"'
                   r' font="(\d+)"[^>]*>(.*?)</text>', re.S)
_OUTLINE = re.compile(r'<(/?)outline>|<item(?: page="(\d+)")?>(.*?)</item>', re.S)


@dataclass(slots=True)
class Font:
    size: float
    family: str
    color: str


@dataclass(slots=True)
class Span:
    """A run of text in one font, as the page places it: points from the top left."""

    x0: float
    y0: float
    x1: float
    y1: float
    font: Font
    markup: str


@dataclass(slots=True)
class Page:
    number: int
    width: float
    height: float
    spans: list[Span]


@dataclass
class Info:
    """What the file says about itself."""

    title: str = ""
    author: str = ""
    pages: int = 0
    copying: bool = True
    # What of each page a viewer shows, `(x0, y0, x1, y1)` from the top left
    # of the sheet; only pages whose margins are cut off are listed.
    crops: dict[int, tuple[float, float, float, float]] = field(default_factory=dict)


def available() -> bool:
    """Whether the programs this module needs are all installed."""
    return all(shutil.which(tool) for tool in TOOLS)


def _limits() -> None:
    import resource  # not there on every system, like the limits themselves

    for what, most in ((resource.RLIMIT_AS, MEMORY), (resource.RLIMIT_CPU, CPU_SECONDS)):
        soft, hard = resource.getrlimit(what)
        ceilings = [most] + [value for value in (soft, hard) if value != resource.RLIM_INFINITY]
        resource.setrlimit(what, (min(ceilings), hard))


def _start(tool: str, *arguments: str, **streams: object) -> subprocess.Popen:
    settings = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL, **streams}
    environment = dict(os.environ, LC_ALL="C.UTF-8")
    try:
        return subprocess.Popen([tool, *arguments], env=environment, preexec_fn=_limits, **settings)
    except FileNotFoundError:
        raise ReaderError("unsupported", "Reading PDF files needs poppler, which isn't installed.") from None


def _pdfinfo(path: str, *arguments: str) -> str:
    process = _start("pdfinfo", *arguments, path, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out, complaint = process.communicate()
    if process.returncode:
        if b"password" in complaint.lower():
            raise ReaderError("unsupported", LOCKED)
        raise ReaderError("corrupt", _DAMAGED)
    return out.decode("utf-8", "replace")


def info(path: str, *, boxes: bool = False) -> Info:
    """The title, author and number of pages; with `boxes`, what is shown of each page."""
    fields = dict(_FIELD.findall(_pdfinfo(path, "-enc", "UTF-8")))
    found = Info(fields.get("Title", "").strip(), fields.get("Author", "").strip())
    pages = fields.get("Pages", "").strip()
    found.pages = min(int(pages), MAX_PAGES) if pages.isdigit() else 0
    if not found.pages:
        raise ReaderError("corrupt", _NO_PAGES)
    found.copying = "copy:no" not in fields.get("Encrypted", "")
    if boxes:
        found.crops = _crops(_pdfinfo(path, "-box", "-f", "1", "-l", str(found.pages)))
    return found


def _crops(text: str) -> dict[int, tuple[float, float, float, float]]:
    pages: dict[int, dict[str, list[float]]] = {}
    for number, name, value in _BOX.findall(text):
        try:
            pages.setdefault(int(number), {})[name] = [float(part) for part in value.split()[:4]]
        except ValueError:
            continue
    crops = {}
    for number, boxes in pages.items():
        media, crop = boxes.get("MediaBox", []), boxes.get("CropBox", [])
        # A turned page has its boxes unturned; it is shown whole.
        if len(media) != 4 or len(crop) != 4 or boxes.get("rot", [0])[:1] != [0]:
            continue
        shown = (max(0.0, crop[0] - media[0]), max(0.0, media[3] - crop[3]),
                 min(media[2], crop[2]) - media[0], media[3] - max(media[1], crop[1]))
        sheet = (0.0, 0.0, media[2] - media[0], media[3] - media[1])
        if shown[2] - shown[0] < 36 or shown[3] - shown[1] < 36:
            continue
        if any(abs(a - b) > 1 for a, b in zip(shown, sheet)):
            crops[number] = shown
    return crops


def text(path: str, scratch: str, last: int = 1) -> tuple[list[Page], list[dict]]:
    """The text of the pages up to `last`, each piece with its place on the page,
    and the document's own outline.

    The outline is `[{"t", "d", "page"}]`, `page` 0 for an entry that only
    groups others. Text drawn invisibly - what a scanner read under a picture
    of the page - is not given.
    """
    # Pictures are unpacked even though none are asked for, so a long scan
    # takes minutes to say that it has no text: the pages are shared out.
    each = max(_SHARE, -(-last // WORKERS))
    firsts = range(1, last + 1, each)
    bases = [os.path.join(scratch, "text%d" % first) for first in firsts]
    commands = (("pdftohtml", "-xml", "-i", "-q", "-nomerge", "-noroundcoord", "-fontfullname",
                 "-enc", "UTF-8", "-zoom", str(_ZOOM), "-wbt", _WORD_GAP,
                 "-f", str(first), "-l", str(min(last, first + each - 1)), path, base)
                for first, base in zip(firsts, bases))
    pages: list[Page] = []
    outline: list[dict] = []
    room = MAX_XML
    for position, _ in enumerate(_in_turn(commands)):
        name = bases[position] + ".xml"
        try:
            room -= os.path.getsize(name)
            if room < 0:
                raise ReaderError("corrupt", "This PDF is too large to open.")
            with open(name, "rb") as handle:
                source = spelled_out(handle.read().decode("utf-8", "replace"))
            os.unlink(name)
        except OSError:
            continue
        found, end = _read_pages(source)
        pages.extend(found)
        # Each share comes with the whole outline.
        outline = outline or _outline(source[end:])
    return pages, outline


def spelled_out(text: str) -> str:
    """Text with its joined letters, such as "\ufb01", as the letters they are."""
    return _LIGATURE.sub(lambda match: _LIGATURES[match.group()], text)


def _read_pages(source: str) -> tuple[list[Page], int]:
    """The pages in pdftohtml's XML, and where in it the last of them ends."""
    fonts: dict[str, Font] = {}
    pages = []
    end = 0
    for match in _PAGE.finditer(source):
        end = match.end()
        number, height, width, body = match.groups()
        for name, size, family, color in _FONT.findall(body):
            fonts[name] = Font(abs(float(size)) / _ZOOM, html.unescape(family).rpartition("+")[2], color)
        spans = []
        for top, left, across, down, font, markup in _TEXT.findall(body):
            x, y = float(left) / _ZOOM, float(top) / _ZOOM
            spans.append(Span(x, y, x + float(across) / _ZOOM, y + float(down) / _ZOOM,
                              fonts.get(font) or Font(10.0, "", "#000000"), markup))
        pages.append(Page(int(number), float(width) / _ZOOM, float(height) / _ZOOM, spans))
    return pages, end


def _outline(source: str) -> list[dict]:
    entries = []
    depth = -1
    for closing, page, title in _OUTLINE.findall(source):
        if title or page:
            entries.append({"t": html.unescape(title), "d": max(0, depth), "page": int(page or 0)})
        else:
            depth += -1 if closing else 1
    return entries


def _in_turn(commands: Iterable[tuple[str, ...]]) -> Iterator[None]:
    """Run programs a few at a time; yields as each has finished, in the order given."""
    waiting = iter(commands)
    running: deque[subprocess.Popen] = deque()
    try:
        while True:
            while len(running) < WORKERS and (command := next(waiting, None)) is not None:
                running.append(_start(*command))
            if not running:
                return
            running[0].wait()
            running.popleft()
            yield
    finally:
        for process in running:
            process.kill()
            process.wait()


def rasters(path: str, pages: Iterable[int], dpi: int, scratch: str) -> Iterator[tuple[int, int, int, bytes]]:
    """Small grey pictures of pages, as `(page, width, height, one byte a pixel)`.

    `pages` is in ascending order. A page that cannot be drawn is left out.
    """
    runs = _runs(pages)
    # However small the picture, a page of a scan has to be unpacked in full
    # to make it: a third of a second each, and a book has hundreds.
    commands = (("pdftoppm", "-q", "-gray", "-r", str(dpi), "-f", str(first), "-l", str(last),
                 path, os.path.join(scratch, "look%d" % position))
                for position, (first, last) in enumerate(runs))
    for position, _ in enumerate(_in_turn(commands)):
        # The pages are numbered with as many digits as the longest number has.
        found = {}
        start = "look%d-" % position
        for name in os.listdir(scratch):
            number = name.removeprefix(start).removesuffix(".pgm")
            if name.startswith(start) and number.isdigit():
                found[int(number)] = os.path.join(scratch, name)
        for number in sorted(found):
            with open(found[number], "rb") as handle:
                picture = _read_pgm(handle)
            os.unlink(found[number])
            if picture is not None:
                yield number, *picture


def _runs(numbers: Iterable[int]) -> list[tuple[int, int]]:
    """Numbers as `(first, last)`, no run longer than one program is given to do."""
    runs: list[tuple[int, int]] = []
    for number in numbers:
        if runs and number == runs[-1][1] + 1 and number - runs[-1][0] < _RUN:
            runs[-1] = (runs[-1][0], number)
        else:
            runs.append((number, number))
    return runs


def _read_pgm(stream) -> tuple[int, int, bytes] | None:
    if stream.readline(16).strip() != b"P5":
        return None
    try:
        width, height = map(int, stream.readline(32).split())
        stream.readline(16)
    except ValueError:
        return None
    if width <= 0 or height <= 0 or width * height > 64 * 1024 * 1024:
        return None
    data = stream.read(width * height)
    return (width, height, data) if len(data) == width * height else None


@dataclass(slots=True)
class Drawing:
    """A part of a page to be drawn: the box is in points from the top left."""

    page: int
    box: tuple[float, float, float, float]
    dpi: int = 150
    # Line work and type stay crisp as PNG; photographs and scans are far
    # smaller as JPEG.
    lossless: bool = False


def draw(path: str, wanted: Iterable[Drawing], scratch: str) -> Iterator[tuple[int, bytes]]:
    """Draw parts of pages, a few at a time; yields `(position in wanted, picture)` in order.

    One that cannot be drawn yields no bytes.
    """
    wanted = list(wanted)
    bases = [os.path.join(scratch, "draw%d" % position) for position in range(len(wanted))]
    commands = (_drawing(path, drawing, base) for drawing, base in zip(wanted, bases))
    for position, _ in enumerate(_in_turn(commands)):
        name = bases[position] + (".png" if wanted[position].lossless else ".jpg")
        data = b""
        try:
            with open(name, "rb") as handle:
                data = handle.read()
            os.unlink(name)
        except OSError:
            pass
        yield position, data


def _drawing(path: str, drawing: Drawing, base: str) -> tuple[str, ...]:
    scale = drawing.dpi / 72
    x0, y0, x1, y1 = (int(round(value * scale)) for value in drawing.box)
    kind = ("-png",) if drawing.lossless else ("-jpeg", "-jpegopt", "quality=86")
    return ("pdftoppm", "-q", *kind, "-r", str(drawing.dpi), "-singlefile",
            "-f", str(drawing.page), "-l", str(drawing.page),
            "-x", str(max(0, x0)), "-y", str(max(0, y0)),
            "-W", str(max(1, x1 - x0)), "-H", str(max(1, y1 - y0)), path, base)


def cover(path: str, scratch: str, width: int = 600) -> bytes | None:
    """The first page as a picture `width` pixels wide."""
    base = os.path.join(scratch, "cover")
    process = _start("pdftoppm", "-q", "-jpeg", "-cropbox", "-singlefile", "-f", "1", "-l", "1",
                     "-scale-to-x", str(width), "-scale-to-y", "-1", path, base)
    process.wait()
    try:
        with open(base + ".jpg", "rb") as handle:
            return handle.read()
    except OSError:
        return None
