"""PDF files: their words set again as a book's, and what is not words shown as printed.

Text is taken off the page and flows like that of any other book. Pictures,
diagrams, tables with ruled lines and displayed mathematics are cut out of
the page as pictures. A page with no text that can be taken - a scan, a
slide, a font that does not say what its letters are - is shown whole.
"""

from __future__ import annotations

import itertools
import os
import re
import tempfile
from collections import Counter
from dataclasses import dataclass, field

from . import images, layout, poppler
from .blocks import BOLD, SUPER, BookBuilder, Inline, clean, plain_text
from .book import Book, Meta
from .errors import ReaderError
from .ink import Ink
from .layout import Box, Line, Para, Setting, around
from .library import display_author, title_from_filename
from .pictures import Pictures, image_block
from .poppler import Drawing
from .toc import build_toc

_NOTHING = "This PDF has nothing in it that can be shown."

# The page is looked at in these many dots an inch: enough to find a drawing;
# more to find the space between two lines of a scan.
_LOOK = 36
_LOOK_CLOSE = 72
_DRAW = 150
# How wide, in pixels, a page shown whole is drawn; the most any picture may be.
_WIDE = 1240
_WIDEST = 2000
_TALLEST = 3200
_RULE = 5.0
# The least width of a table that has only rules.
_RULED = 100
_SPECK = 20.0
_TOUCHING = 8.0
_APART = 30.0
# The space left round a picture, in points.
_MARGIN = 3.0
_LABEL = 34
# With less text than this a page, wide pages are slides.
_SLIDE_TEXT = 900
# How wide for its height a sheet with two pages of a book on it is, and how
# many there have to be.
_SPREAD = (1.15, 1.75)
_SPREADS = 4
_BLANK = 60
# How far off, in entries, the one before may be in a list with letters.
_LIST = 30
_CONTENTS_FROM = 20
_CONTENTS_STEP = 10
_MIN_TITLES = 3

_OFFICE = re.compile(r"^(?:microsoft (?:word|powerpoint|excel)|powerpoint presentation|word document)\s*-?\s*", re.I)
_FILE_ENDING = re.compile(r"\.(?:docx?|pptx?|xlsx?|pdf|indd|qxd|qxp|tex|dvi|ps|rtf|odt|pages|cdr|ai|fm)$", re.I)
_NO_TITLE = frozenset(("untitled", "title", "document", "document1", "presentation1", "slide 1", "cover",
                       "book", "none", "unknown", "layout 1", "no job name"))
_NO_AUTHOR = frozenset(("user", "admin", "administrator", "owner", "author", "unknown", "none", "default",
                        "guest", "pc", "windows user", "microsoft office user", "anonymous"))
_NUMBERED = re.compile(r"(?:chapter|part|section|appendix|book|unit|lesson|lecture|module)\s+(?:\d{1,3}|[ivxlc]+|[a-z])"
                       r"[.:]?|\d{1,2}", re.I)
# "ChAPTER", but not "McDONALD".
_SMALL_IN_CAPITALS = re.compile(r"\b(?!Ma?c|[DL][aei]|Van)(?=\w{5})[A-Z]+[a-z]{1,2}[A-Z]{3,}\b"
                                r"|\b(?=\w{6})[A-Z]{4,}[a-z][A-Z]{2}\b")
_SMALL = frozenset("a an and as at but by for from in is of on or the to with your my".split())
_FORMULA_NUMBER = re.compile(r"\(\d+(?:\.\d+)*[a-z]?\)")
# "Lawrence, D. H. (David Herbert), 1885-1930", as libraries write names.
_CATALOGUED = re.compile(r"\s*(?:\([^()]*\))?,\s*(?:b\.\s*)?\d{4}\??(?:\s*-\s*(?:\d{4}\??)?)?\.?$")
_NOTE_SIGN = re.compile(r"([^*†‡§]*)([*†‡§]{1,3})([^*†‡§]*)")
_ONLY_SIGN = re.compile(r"[*†‡§]{1,3}")
_SLUG = re.compile(r"[^\s_]+(?:[-_][^\s_-]+){2,}")


# ---------------------------------------------------------------- the library


def _title(declared: str, path: str, scratch: str) -> str:
    """The title a PDF declares when a person wrote it, else its file name, or
    the largest words on its first page when the file is named by a number.

    Programs leave the name of the file they printed, or of a layout, there.
    """
    name = _file_title(path)
    title = plain_text(clean(_OFFICE.sub("", declared)))
    # Libraries put a space before the colon too, and may go on to a third title.
    title = ": ".join(part.strip() for part in title.split(" : ")[:2])
    if _believable(title):
        return title
    if len(re.findall(r"[^\W\d_]{3,}", name)) >= 2:
        return name
    return _printed_title(path, scratch) or name


def _file_title(path: str) -> str:
    name = title_from_filename(path)
    if _SLUG.fullmatch(name):
        name = name.replace("-", " ").strip()
        name = name[:1].upper() + name[1:]
    return name


def _printed_title(path: str, scratch: str) -> str:
    pages, _ = poppler.text(path, scratch, last=1)
    lines = layout.lines_of(pages[0]) if pages else []
    if not lines or not layout.readable(" ".join(line.text for line in lines)):
        return ""
    size = max(line.size for line in lines if len(line.text.strip()) > 3) if any(
        len(line.text.strip()) > 3 for line in lines) else 0
    largest = [line.text.strip() for line in lines if line.size >= 0.97 * size]
    text = plain_text(" ".join(largest))
    if size < 1.3 * layout.body_size([lines]) or len(largest) > 4 or len(text) > 150:
        return ""
    return text.rstrip(" :,–—-") if _believable(text) else ""


def _believable(title: str) -> bool:
    """Whether a person would call this a title."""
    letters = sum(1 for char in title if char.isalpha())
    if letters < 3 or title.casefold() in _NO_TITLE or _FILE_ENDING.search(title):
        return False
    if "_" in title or "\\" in title or " " not in title and ("." in title or "/" in title):
        return False
    if title.casefold().startswith(("untitled", "http:", "https:")):
        return False
    # With more figures than letters it is a job number.
    return sum(1 for char in title if char.isdigit()) <= letters


def _authors(declared: str) -> list[str]:
    names = [_CATALOGUED.sub("", plain_text(clean(name))) for name in re.split(r"[;&]|\band\b", declared)]
    # A single small word is somebody's login, not their name.
    return [name for name in names
            if name and name.casefold() not in _NO_AUTHOR and not (" " not in name and name.islower())
            and not any(char in name for char in "@\\_")]


def read_meta(path: str) -> Meta:
    """The title and author when they are believable, and the first page as the cover."""
    info = poppler.info(path)
    with tempfile.TemporaryDirectory(prefix="reader-pdf-") as scratch:
        cover = poppler.cover(path, scratch)
        title = _title(info.title, path, scratch)
    return Meta(title, _authors(info.author), "", cover)


# ---------------------------------------------------------------- pictures on a page


@dataclass(slots=True)
class _Region:
    """A part of a page that is shown as it is printed."""

    box: Box
    lossless: bool = True
    table: bool = False
    # Heights at which it can be parted without cutting through words.
    cuts: list[float] = field(default_factory=list)
    # The half of the sheet it may not reach out of, when that is two pages;
    # and how much print that has on it.
    half: Box | None = None
    print: int = 0
    # Which way it has to be turned to be read: 1 to the right, -1 to the left.
    turn: int = 0


@dataclass
class _Page:
    number: int
    width: float
    height: float
    shown: Box
    lines: list[Line]
    # Where all of its text is, running heads too.
    inked: list[Box] = field(default_factory=list)
    whole: bool = False
    turn: int = 0
    regions: list[_Region] = field(default_factory=list)
    # The same as two pages side by side, if it could be that.
    halves: list[_Region] = field(default_factory=list)
    # Frames and coloured panels with text in them.
    panels: list[Box] = field(default_factory=list)
    # The level lines drawn on it.
    rules: list[Box] = field(default_factory=list)
    items: list[Para | int] = field(default_factory=list)


def _centre_in(line: Line, box: Box) -> bool:
    return _within(line.box, box)


def _regions(ink: Ink, lines: list[Line], rules: list[Box]) -> tuple[list[_Region], list[Box]]:
    """What is drawn on a page apart from its rules; the frames and coloured
    panels round some of its text are given separately."""
    found = []
    panels = []
    for mark in ink.marks():
        if min(mark.width, mark.height) < _RULE or max(mark.width, mark.height) < _SPECK:
            continue
        inside = [line for line in lines if _centre_in(line, mark.box)]
        # Running text that goes in from beside it.
        cut = [line for line in lines if not inside and len(line.text) >= 20 and line.x0 < mark.box[0] < line.x1
               and min(line.x1, mark.box[2]) - mark.box[0] >= 0.25 * mark.width
               and mark.box[1] < (line.y0 + line.y1) / 2 < mark.box[3]]
        if len(cut) >= 2 and (ink.cells_inside(mark, mark.box) <= 0.02 * len(mark.cells)
                              or sum(line.size for line in cut) >= 0.3 * mark.height):
            # One end of a frame whose lines have come apart, or of the paper drawn under some text.
            panels.append(around([mark.box] + [line.box for line in cut]))
            continue
        across, down = ink.strokes(mark)
        table = len(inside) >= 4 and across >= 3
        if inside:
            words = around(line.box for line in inside)
            # A frame, or an oval, drawn round some words is not a picture of
            # them; nor is a panel of one colour behind them.
            if ink.cells_inside(mark, words) <= 0.02 * len(mark.cells) or ink.flat(mark.box):
                panels.append(mark.box)
                continue
            running = [line for line in inside if len(line.text) >= 40]
            if len(running) >= 8 and not table:
                continue
        x0, y0, x1, y1 = mark.box
        area = max(1.0, (x1 - x0) * (y1 - y0)) * ink.scale * ink.scale
        found.append(_Region(mark.box, ink.amount(mark.box) < 0.45 * area or table, table))
    return found + _ruled(rules, lines), panels


def _ruled(rules: list[Box], lines: list[Line]) -> list[_Region]:
    """Tables with nothing but a few rules of one length above, below and between their rows."""
    found = []
    left = sorted(rules, key=lambda box: box[1])
    while left:
        first = left.pop(0)
        alike = [first]
        for box in left:
            if abs(box[0] - first[0]) > 6 or abs(box[2] - first[2]) > 6:
                continue
            between = [line for line in lines if alike[-1][1] < (line.y0 + line.y1) / 2 < box[3]
                       and first[0] - 6 < (line.x0 + line.x1) / 2 < first[2] + 6]
            # Text of the full width between two rules is not in a table.
            wide = first[2] - first[0]
            full = [line for line in between if line.x1 - line.x0 > 0.8 * wide and line.x0 - first[0] < 0.1 * wide]
            if not between or len(full) > 0.3 * len(between) or any(layout.is_caption(line.text) for line in between):
                break
            alike.append(box)
        if len(alike) >= 2:
            box = around(alike)
            inside = [line for line in lines if _centre_in(line, box)]
            rows = {round(line.y0 / 3) for line in inside}
            rest = _open_rows(box, inside, lines)
            cells = len(inside) >= 1.5 * len(rows) or len(alike) >= 4 and _in_cells(alike, inside)
            if cells and (len(alike) >= 3 or len(inside) >= 3 and rest):
                found.append(_Region(around([box] + rest), table=True))
        left = [box for box in left if not any(box is other for other in alike)]
    return found


def _in_cells(rules: list[Box], lines: list[Line]) -> bool:
    """Whether most of the spaces between rules have words side by side in them."""
    several = 0
    for above, below in zip(rules, rules[1:]):
        between = [line for line in lines if above[1] < (line.y0 + line.y1) / 2 < below[3]]
        several += any(abs(a.y0 - b.y0) < 3 and b.x0 > a.x1 for a in between for b in between)
    return several >= 0.6 * (len(rules) - 1)


def _cut_tables(page: _Page, setting: Setting) -> None:
    """Make pictures of the tables that have no lines, or too few, to be known by."""
    found = layout.tables(page.lines, setting)
    for table in found:
        box = table.box
        # A rule over or under it is part of it.
        own = [rule for rule in page.rules if -8 <= box[1] - rule[3] <= 8 or -8 <= rule[1] - box[3] <= 8]
        box = around([box] + [rule for rule in own if rule[0] > box[0] - 24 and rule[2] < box[2] + 24])
        page.regions.append(_Region(box, table=True))
    if found:
        _settle(page, setting.body)


def _open_rows(box: Box, inside: list[Line], lines: list[Line]) -> list[Box]:
    """The rows under the last rule of a table that goes on overleaf."""
    columns = [line for line in lines if line.y0 >= box[3] - 2 and any(abs(line.x0 - cell.x0) < 3 for cell in inside)]
    rows = [line for line in columns if line.y0 <= box[3] + 8]
    if len(rows) < 2:
        return []
    for line in sorted(columns, key=lambda line: line.y0):
        if 0 < line.y0 - rows[-1].y0 < 2 * line.size or abs(line.y0 - rows[-1].y0) < 3:
            rows.append(line)
    return [line.box for line in rows]


def _far(a: Box, b: Box) -> float:
    """The gap between two boxes, the larger of across and down; 0 when they touch."""
    return max(b[0] - a[2], a[0] - b[2], b[1] - a[3], a[1] - b[3], 0.0)


def _settle(page: _Page, body: float) -> None:
    """Join the pieces of one picture and take into it the labels around it."""
    prose = _prose(page.lines)
    captions = _captions(page.lines)
    left = page.lines
    regions = [region for region in _joined(page.regions, prose)
               if region.box[2] - region.box[0] >= 24 and region.box[3] - region.box[1] >= 14]
    # What a picture takes in can bring it up against another.
    for _ in range(3):
        for region in regions:
            region.table = region.table or _is_grid([line for line in left if _centre_in(line, region.box)])
            for _ in range(5):
                taken = [line for line in left if _centre_in(line, region.box)
                         or _belongs(line, region, left, body) and not any(line is part for part in captions)]
                if not taken:
                    break
                region.box = around([region.box] + [line.box for line in taken])
                left = [line for line in left if not any(line is label for label in taken)]
            heads = _heads(region, left, page.inked) if region.table else []
            heads = [line for line in heads if not any(line is part for part in captions + prose)]
            region.box = around([region.box] + [line.box for line in heads])
            left = [line for line in left if not any(line is head for head in heads)]
        count = len(regions)
        regions = _joined(regions, prose)
        if len(regions) == count:
            break
    for region in regions:
        if region.table:
            region.cuts = _between([box for box in page.inked if _within(box, region.box)], region.box)
    page.lines = left
    page.regions = regions


def _heads(region: _Region, lines: list[Line], inked: list[Box]) -> list[Line]:
    """The names of a table's columns, when they stand over what shows it is one."""
    x0, y0, x1, _ = region.box
    cells = [box for box in inked if _within(box, region.box)]
    near = [line for line in lines if len(line.text.strip()) <= _LABEL and line.y1 <= y0 + 3
            and y0 - line.y0 < 6 * line.size and x0 - 3 <= line.x0 <= x1 and line.x1 <= x1 + 24
            and sum(1 for cell in cells if abs(cell[0] - line.x0) < 2 or abs(cell[2] - line.x1) < 2
                    or abs(cell[0] + cell[2] - line.x0 - line.x1) < 3) >= 2
            and not _in_text(line, lines)]
    over: list[Line] = []
    for line in sorted(near, key=lambda line: -line.y1):
        # Each is close over the table, or over another that is.
        if min([y0, *(other.y0 for other in over if other.y0 > line.y0 + 3)]) - line.y1 < 1.3 * line.size:
            over.append(line)
    level = any(abs(a.y0 - b.y0) < 3 and b.x0 > a.x1 for a in over for b in over)
    return over if level else []


def _is_grid(lines: list[Line]) -> bool:
    """Whether the words in a picture are the cells of a table."""
    rows = Counter(round((line.y0 + line.y1) / 6) for line in lines if len(line.text) <= _LABEL)
    return sum(1 for count in rows.values() if count >= 3) >= 4


def _prose(lines: list[Line]) -> list[Line]:
    """The lines of running text: long ones, and those of a narrow column,
    where one stands under another."""
    found = []
    for line in lines:
        if len(line.text) >= 40:
            found.append(line)
        elif len(line.text) >= 20:
            under = [other for other in lines if other is not line and len(other.text) >= 20
                     and abs(other.x0 - line.x0) < 3 and abs(other.size - line.size) < 0.5
                     and abs(other.y0 - line.y0) < 4.5 * line.size]
            if len(under) >= 4:
                found.append(line)
    return found


def _joined(regions: list[_Region], prose: list[Line]) -> list[_Region]:
    """One region for those that touch, unless running text would be drawn into it."""
    regions = list(regions)
    joined = True
    while joined and len(regions) > 1:
        joined = False
        for first in range(len(regions)):
            for second in range(first + 1, len(regions)):
                a, b = regions[first], regions[second]
                box = around((a.box, b.box))
                if _far(a.box, b.box) > _TOUCHING and not _side_by_side(a.box, b.box):
                    continue
                if any(_centre_in(line, box) and not _centre_in(line, a.box) and not _centre_in(line, b.box)
                       for line in prose):
                    continue
                regions[first] = _Region(box, a.lossless and b.lossless, a.table or b.table)
                del regions[second]
                joined = True
                break
            if joined:
                break
    return regions


def _side_by_side(a: Box, b: Box) -> bool:
    """Whether two pictures stand in one row: the bars of a chart, a pair of diagrams."""
    level = min(a[3], b[3]) - max(a[1], b[1])
    return level > 0.5 * min(a[3] - a[1], b[3] - b[1]) and max(b[0] - a[2], a[0] - b[2]) <= _APART


def _belongs(line: Line, region: _Region, lines: list[Line], body: float) -> bool:
    """Whether a line beside a picture is one of its labels, or a cell at a table's edge."""
    box = region.box
    if region.table and box[1] - 2 <= (line.y0 + line.y1) / 2 <= box[3] + 2:
        across = min(line.x1, box[2]) - max(line.x0, box[0])
        return across > 0.25 * (line.x1 - line.x0) or -24 <= across and len(line.text.strip()) <= _LABEL
    return (len(line.text.strip()) <= _LABEL and line.size <= 1.1 * body
            and _far(line.box, box) <= 10 and not _in_text(line, lines))


def _captions(lines: list[Line]) -> list[Line]:
    """The lines of every caption on a page."""
    found: list[Line] = []
    down = sorted(lines, key=lambda line: (round(line.y0), line.x0))
    for first in down:
        if not layout.is_caption(first.text):
            continue
        own = [first]
        for line in down:
            level = [other for other in lines if other is not line and abs(other.y0 - line.y0) < 3
                     and 0 < other.x0 - line.x1 < 60 and abs(other.size - line.size) < 0.5]
            if abs(line.y0 - first.y0) < 3 and 0 < line.x0 - own[-1].x1 < 2.5 * line.size or (
                    abs(line.x0 - first.x0) < 3 and abs(line.size - first.size) < 0.5 and not level
                    and 0 < line.y0 - own[-1].y0 < 1.7 * line.size):
                own.append(line)
        found += own
    return found


def _in_text(line: Line, lines: list[Line]) -> bool:
    """Whether a short line is the end, or the start, of running text."""
    return any(other is not line and len(other.text) >= 30 and abs(other.size - line.size) < 0.5
               and abs(other.x0 - line.x0) < 3 and abs(other.y0 - line.y0) < 2.2 * line.size
               for other in lines)


def _within(box: Box, other: Box) -> bool:
    return (other[0] <= (box[0] + box[2]) / 2 <= other[2]
            and other[1] <= (box[1] + box[3]) / 2 <= other[3])


def _between(words: list[Box], box: Box) -> list[float]:
    """The heights in a box at which none of the words in it is cut through."""
    cuts: list[float] = []
    bottom = box[1]
    for _, top, _, end in sorted(words, key=lambda each: each[1]):
        if top >= bottom > box[1] and (not cuts or bottom - cuts[-1] >= 6):
            cuts.append((bottom + top) / 2)
        bottom = max(bottom, end)
    return cuts


def _formulas(page: _Page) -> None:
    """Displayed mathematics, whose signs stand above and below one another, is
    cut out as a picture."""
    signs = [line for line in page.lines
             if line.math >= 0.3 and len([word for word in line.text.split() if len(word) > 3]) <= 4]
    if not signs:
        return
    boxes: list[Box] = []
    for line in signs:
        if line.x1 - line.x0 < 12:
            continue
        near = next((n for n, box in enumerate(boxes) if _far(box, line.box) <= 0.8 * line.size), None)
        if near is None:
            boxes.append(line.box)
        else:
            boxes[near] = around((boxes[near], line.box))
    for box in boxes:
        # The rest of the same formula: whatever short piece touches it.
        for _ in range(3):
            parts = [line for line in page.lines
                     if _far(line.box, box) <= 3 and len(line.text.strip()) <= 30 and not _in_text(line, page.lines)]
            grown = around([box] + [line.box for line in parts])
            if grown == box:
                break
            box = grown
        if any(len(line.text) > 45 and line.math < 0.3 and _far(line.box, box) <= 0 for line in page.lines):
            continue
        # Its number stands at the margin of the same line.
        level = [line for line in page.lines if min(line.y1, box[3]) - max(line.y0, box[1]) > 0.5 * line.height]
        if any(len(line.text.strip()) > 45 for line in level):
            continue
        box = around([box] + [line.box for line in level])
        page.regions.append(_Region(box))
        page.lines = [line for line in page.lines if not _centre_in(line, box)]


# ---------------------------------------------------------------- the whole file


def _pages(path: str, info: poppler.Info, scratch: str) -> tuple[list[_Page], list[dict]]:
    """Every page with its lines, and whether it is to be shown as it is."""
    source, outline = poppler.text(path, scratch, info.pages) if info.copying else ([], [])
    layout.space_stops(source)
    texts = {page.number: page for page in source}
    pages = []
    for number in range(1, info.pages + 1):
        text = texts.get(number)
        if text is None:
            pages.append(_Page(number, 0, 0, (0, 0, 0, 0), [], [], True))
            continue
        shown = info.crops.get(number) or (0.0, 0.0, text.width, text.height)
        lines = layout.lines_of(text, shown)
        page = _Page(number, text.width, text.height, shown, lines, layout.boxes_of(text))
        page.turn = layout.turned(text)
        page.whole = bool(page.turn) or not layout.readable(" ".join(line.text for line in lines))
        pages.append(page)
    told = [page for page in pages if not page.whole]
    wide = sum(1 for page in told if page.width > 1.15 * page.height)
    letters = sum(len(line.text) for page in told for line in page.lines)
    if told and wide >= 0.6 * len(told) and letters < _SLIDE_TEXT * len(told):
        # Slides: words placed about a wide page mean nothing apart from it.
        for page in pages:
            page.whole = True
    return pages, [] if _file_names(outline) else outline


def _look(path: str, pages: list[_Page], body: float, scratch: str) -> None:
    """Look at every page for what is drawn on it."""
    by_number = {page.number: page for page in pages}
    marks: Counter = Counter()
    told = [page.number for page in pages if not page.whole]
    for number, width, height, grey in poppler.rasters(path, told, _LOOK, scratch):
        page = by_number[number]
        ink = Ink(width, height, grey, _LOOK)
        page.rules = ink.rules(_RULED)
        ink.erase(page.inked)
        page.regions, page.panels = _regions(ink, page.lines, page.rules)
        marks.update({_place(region.box) for region in page.regions})
        marks.update({_place(panel) for panel in page.panels})
    often = max(4, 0.06 * len(told))
    for page in pages:
        if page.whole:
            continue
        # A mark in the same place on page after page is the design's.
        page.regions = [region for region in page.regions if marks[_place(region.box)] < often]
        page.regions = [region for region in page.regions if _overlap(region.box, page.shown)]
        # One as tall as the page is how the page is decorated.
        page.panels = [panel for panel in page.panels if marks[_place(panel)] < often
                       and panel[3] - panel[1] < 0.5 * (page.shown[3] - page.shown[1])]
        _formulas(page)
        _settle(page, body)
        covered = sum((region.box[2] - region.box[0]) * (region.box[3] - region.box[1])
                      for region in page.regions)
        sheet = (page.shown[2] - page.shown[0]) * (page.shown[3] - page.shown[1])
        if covered > 0.6 * sheet and sum(len(line.text) for line in page.lines) < 200:
            boxes = [region.box for region in page.regions] + [line.box for line in page.lines]
            whole = _Region(around(boxes), all(region.lossless for region in page.regions))
            words = [box for box in page.inked if _within(box, whole.box)]
            if len(words) >= 12:
                whole.cuts = _between(words, whole.box)
            page.regions = [whole]
            page.lines = []


def _place(box: Box) -> tuple[int, ...]:
    return tuple(round(value / 6) for value in box)


def _overlap(box: Box, shown: Box) -> bool:
    return min(box[2], shown[2]) - max(box[0], shown[0]) > 8 and min(box[3], shown[3]) - max(box[1], shown[1]) > 8


def _look_whole(path: str, pages: list[_Page], info: poppler.Info, scratch: str) -> None:
    """Find what part of each page shown whole has something on it, and where it can be cut."""
    by_number = {page.number: page for page in pages if page.whole}
    for number, width, height, grey in poppler.rasters(path, sorted(by_number), _LOOK_CLOSE, scratch):
        page = by_number[number]
        ink = Ink(width, height, grey, _LOOK_CLOSE)
        page.width, page.height = width / ink.scale, height / ink.scale
        page.shown = info.crops.get(number) or (0.0, 0.0, page.width, page.height)
        box = ink.bounds(page.shown)
        # A page with a colour of its own, or a picture to its edges, is all of it.
        if box is not None:
            page.regions = [_Region(box, lossless=False, cuts=[] if page.turn else ink.cuts(box), turn=page.turn)]
            page.halves = _halves(ink, page.shown)
    kept = [page for page in by_number.values() if page.regions]
    _part_spreads(kept)
    _even_out(kept)


def _shape(box: Box) -> float:
    return (box[2] - box[0]) / max(1.0, box[3] - box[1])


def _halves(ink: Ink, shown: Box) -> list[_Region]:
    """A page as the two pages of an open book."""
    if not 0.95 < _shape(shown) < _SPREAD[1]:
        return []
    found = []
    for half in ink.halves(shown) or ():
        box = ink.bounds(half)
        if box is not None:
            found.append(_Region(box, lossless=False, cuts=ink.cuts(box), half=half, print=ink.print(half)))
    return found


def _part_spreads(pages: list[_Page]) -> None:
    """Show a book scanned two pages at a time one page at a time.

    One wide page with a gap down it may be a table or a slide. When nearly
    all of a file is wide pages with one, it is a book lying open.
    """
    wide = [page for page in pages if _SPREAD[0] < _shape(page.shown) < _SPREAD[1]]
    if len(wide) < _SPREADS or 2 * len(wide) < len(pages) \
            or sum(1 for page in wide if page.halves) < 0.75 * len(wide):
        return
    amounts = sorted(half.print for page in pages for half in page.halves)
    # Where the print is black, a page with none is a blank one.
    blank = _BLANK if amounts[len(amounts) // 2] >= 10 * _BLANK else 0
    for page in pages:
        if page.halves:
            page.regions = [half for half in page.halves if half.print >= blank]


def _even_out(pages: list[_Page]) -> None:
    """Cut pages of one size to one width, so that their type does not change
    size from each to the next."""
    sizes: dict[tuple[int, int, bool], list[_Region]] = {}
    size = 0
    widest = 0.0
    for page in sorted((page for page in pages if not page.turn), key=lambda page: page.width):
        # Sheets off a scanner are never quite of one size.
        if page.width > widest:
            size += 1
            widest = 1.05 * page.width
        for region in page.regions:
            # The margins of left and right pages differ.
            left = region.half[0] <= page.shown[0] + 1 if region.half else page.number % 2 == 0
            sizes.setdefault((size, 0 if region.half else round(page.height), left), []).append(region)
    for alike in sizes.values():
        lefts = sorted(region.box[0] for region in alike)
        rights = sorted(region.box[2] for region in alike)
        left, right = lefts[len(lefts) // 10], rights[-1 - len(rights) // 10]
        for region in alike:
            x0, y0, x1, y1 = region.box
            region.box = (min(x0, left), y0, max(x1, right), y1)
            if region.half:
                region.box = (max(region.box[0], region.half[0]), y0, min(region.box[2], region.half[2]), y1)


def _join(pages: list[_Page], setting: Setting) -> None:
    """Carry paragraphs on over the ends of columns and pages.

    A footnote, a picture or a panel may stand between the two halves; a
    heading may not.
    """
    before: list[tuple[Para, int]] = []
    for page in pages:
        kept: list[Para | int] = []
        for item in page.items:
            if isinstance(item, Para):
                above = kept[-1] if kept else None
                if isinstance(above, Para) and _beside(above, item):
                    # The number of a formula, at the margin.
                    above.runs = above.runs + [["   ", 0, ""]] + item.runs
                    continue
                if isinstance(above, Para) and above.kind in ("p", "li") and layout.is_scrap(item, setting.body) \
                        and not above.text.rstrip().endswith((".", "!", "?")) and len(above.text) > 24:
                    above.runs = above.runs + [[" ", 0, ""]] + item.runs
                    continue
                last = _unfinished(before, item, page.number)
                if last is not None:
                    layout.append_line(last.runs, item.runs, setting)
                    last.full = item.full
                    last.lines = item.lines
                    if last is not above:
                        before.append((last, page.number))
                    continue
                if isinstance(above, Para) and above.kind in ("p", "li") and re.match(r"[.,;:)](?:\s|$)", item.text) \
                        and not above.text.rstrip().endswith("."):
                    # The sentence goes on after a formula that stood within it.
                    above.runs = above.runs + item.runs
                    above.full = item.full
                    continue
                before.append((item, page.number))
            kept.append(item)
        page.items = kept


def _unlist(pages: list[_Page]) -> None:
    """Make paragraphs again of those that only begin with somebody's initial:
    in a list of letters B comes after A."""
    items = [item for page in pages for item in page.items if isinstance(item, Para) and item.kind == "li"]
    for position, item in enumerate(items):
        letter = item.marker.strip("().")
        if len(letter) != 1 or not letter.isascii() or not letter.isalpha():
            continue
        near = [other.marker for other in items[max(0, position - _LIST):position + _LIST] if other is not item]
        if letter in "aAiI":
            beside = [chr(ord(letter) + 1), letter * 2]
        else:
            beside = [chr(ord(letter) - 1)]
            if letter in "vVxX":
                beside.append({"v": "iv", "x": "ix"}[letter.lower()] if letter.islower() else
                              {"V": "IV", "X": "IX"}[letter])
        if not any(item.marker.replace(letter, other) in near for other in beside):
            item.runs = [[item.marker + " ", 0, ""]] + item.runs
            item.marker = ""
            item.kind = "p"


def _unfinished(before: list[tuple[Para, int]], item: Para, page: int) -> Para | None:
    """The paragraph that a piece of text goes on with, if any."""
    passed = 0
    lower = item.text.lstrip()[:1].islower()
    for para, number in reversed(before[-12:]):
        # No sentence is left open before a heading, unless that heads a box.
        if para.kind == "h" and not lower or page - number > 2:
            return None
        if para.kind not in ("p", "li") or not layout.alike(para, item):
            continue
        if passed and layout.is_caption(para.text) and number == page:
            continue
        apart = number != page or item.box[1] < para.box[3] or item.box[0] > para.box[2]
        label = passed and not apart and len(para.lines) == 1 and len(para.text) < 45
        # Past a caption or a panel only what plainly is the rest of a sentence.
        if layout.goes_on(para, item, apart) and not label and (not passed or lower):
            # Unless white space was left between the two on purpose.
            wide = not apart and not passed and item.box[1] - para.box[3] > item.size
            return None if wide else para
        passed += 1
    return None


def _beside(para: Para, following: Para) -> bool:
    if para.kind != "p" or not following.lines or not para.lines or not _FORMULA_NUMBER.fullmatch(following.text.strip()):
        return False
    a, b = para.box, following.box
    return b[0] > a[2] and min(a[3], b[3]) - max(a[1], b[1]) > 0.4 * (b[3] - b[1])


# ---------------------------------------------------------------- headings and contents


def _bare(text: str) -> str:
    return "".join(char for char in text.casefold() if char.isalnum())


def _match_outline(pages: list[_Page], outline: list[dict]) -> dict[int, tuple[int, int]]:
    """Which paragraph each outline entry names: `{id(paragraph): (entry, depth)}`.

    An entry says only which page it is on; the line there with the same
    words is where it leads.
    """
    by_number = {page.number: page for page in pages}
    found: dict[int, tuple[int, int]] = {}
    for index, entry in enumerate(outline):
        page = by_number.get(entry["page"])
        wanted = _bare(entry["t"])
        if page is None or len(wanted) < 2:
            continue
        there = []
        for para in page.items:
            if not isinstance(para, Para) or para.kind not in ("p", "h", "li") or id(para) in found:
                continue
            if len(para.lines) > 4:
                continue
            text = _bare(para.marker + para.text)
            # The page may number a title the outline does not, or the reverse.
            if text == wanted or (len(wanted) >= 6 and text.endswith(wanted) and len(text) - len(wanted) <= 12) \
                    or (len(text) >= 6 and wanted.endswith(text) and len(wanted) - len(text) <= 12):
                there.append(para)
        if there:
            # A figure may carry the name of the part it stands in.
            best = max(there, key=lambda para: (para.kind == "h", para.text.lstrip()[:1].isdigit()))
            found[id(best)] = (index, entry["d"])
    return found


def _levels(pages: list[_Page], body: float) -> None:
    """Settle which titles are headings, and give each its level by its size."""
    paras = [item for page in pages for item in page.items if isinstance(item, Para)]
    titles = [para for para in paras if para.kind == "h"]
    small = [para for para in titles if para.size < 1.15 * body]
    if len(paras) >= 12 and len(titles) > 0.4 * len(paras):
        # Where every other line is bold, bold is not what makes a heading.
        for para in small:
            para.kind = "p"
        titles = [para for para in titles if para.kind == "h"]
    sizes = Counter(round(para.size * 2) / 2 for para in titles)
    # What is set in a size met once or twice - on the title page - does not
    # push the chapters down a level.
    steady = sorted((size for size, count in sizes.items() if count >= 3), reverse=True)
    ranks: list[float] = []
    for size in steady or sorted(sizes, reverse=True):
        if not ranks or size < 0.94 * ranks[-1]:
            ranks.append(size)
    for para in titles:
        para.indent = min(6, max(1, sum(1 for size in ranks if size > 1.03 * para.size) + 1))


def _join_numbers(pages: list[_Page]) -> None:
    """Put "Chapter 1" and the title set under it in one heading."""
    for page in pages:
        kept: list[Para | int] = []
        for item in page.items:
            last = kept[-1] if kept else None
            if (isinstance(item, Para) and isinstance(last, Para) and item.kind == last.kind == "h"
                    and _NUMBERED.fullmatch(last.text.strip()) and not _NUMBERED.fullmatch(item.text.strip())
                    and item.box[1] > last.box[1]):
                item.runs = last.runs + [["\n", 0, ""]] + item.runs
                item.size = max(item.size, last.size)
                item.lines = last.lines + item.lines
                kept.pop()
            kept.append(item)
        page.items = kept


def _odd(word: str) -> bool:
    """Whether the capitals of a word are where nobody puts them: "tHe", "FIlterIng"."""
    rises = sum(1 for a, b in zip(word, word[1:]) if a.islower() and b.isupper())
    return rises >= 2 or re.search(r"^[a-z]+[A-Z]|[a-z][A-Z]$|^[A-Z]{2,}[a-rt-z]|^[A-Z]{2,}s.", word) is not None


def _mend_capitals(pages: list[_Page]) -> None:
    """Set right the headings of a book whose small capitals pass for other letters."""
    titles = [item for page in pages for item in page.items if isinstance(item, Para) and item.kind == "h"]
    for para in titles:
        for run in para.runs:
            run[0] = _SMALL_IN_CAPITALS.sub(lambda word: word.group().upper(), run[0])
    strange = []
    for para in titles:
        words = re.findall(r"[^\W\d_]+", para.text)
        odd = sum(1 for word in words if _odd(word))
        if odd and odd >= 0.4 * len(words):
            strange.append(para)
    if len(strange) < 5 or len(strange) < 0.1 * len(titles):
        return
    for para in titles:
        text = para.text
        if any(_odd(word) for word in re.findall(r"[^\W\d_]+", text)):
            words = [word if any(char.isdigit() for char in word)
                     else word.lower() if index and word.strip(",:;").lower() in _SMALL
                     else word[:1].upper() + word[1:].lower() for index, word in enumerate(text.split())]
            para.runs = [[" ".join(words), 0, ""]]
        elif text[:1].islower():
            para.runs[0][0] = text[0].upper() + para.runs[0][0][1:]


# ---------------------------------------------------------------- writing it all down


def _narrowed(runs: list[list]) -> list[list]:
    """The runs of a paragraph with the links to its notes on their signs alone:
    the place that can be clicked is often larger, and takes in words beside it."""
    split = []
    for text, flags, href in runs:
        sign = _NOTE_SIGN.fullmatch(text) if href.startswith("page:") else None
        split += [[part, flags, href] for part in (sign.groups() if sign else [text]) if part]
    links = [run[2] for run in split]
    last = 0
    for index, link in enumerate(links):
        if link or any(char.isalnum() for char in split[index][0]):
            # A full stop or a space within a link is no part of it.
            if link and link == links[last]:
                links[last:index] = [link] * (index - last)
            last = index
    found: list[list] = []
    for link, group in itertools.groupby(range(len(split)), key=lambda index: links[index]):
        parts = [split[index] for index in group]
        if link.startswith("page:"):
            signs = [part[1] & SUPER and part[0].strip().isdigit() or bool(_ONLY_SIGN.fullmatch(part[0].strip()))
                     for part in parts]
            if any(signs):
                parts = [[text, flags, link if sign else ""] for (text, flags, _), sign in zip(parts, signs)]
        found += parts
    return found


class _Writer:
    """Turns pages into the book's blocks."""

    def __init__(self, setting: Setting) -> None:
        self.builder = BookBuilder()
        self.setting = setting

    def _render(self, runs: list[list], drop: int = 0) -> tuple[str, int]:
        inline = Inline()
        for text, flags, href in _narrowed(runs):
            if href.startswith("page:"):
                href = self.builder.link("page", href[5:])
            inline.text(text, flags & ~drop, href)
        return inline.render()

    def para(self, para: Para) -> None:
        if para.kind == "pre":
            self.builder.add({"k": "pre", "t": para.text})
            return
        block: dict = {"k": para.kind}
        runs = para.runs
        if para.kind == "h":
            block["l"] = para.indent or 1
        elif para.kind == "li":
            block["m"] = para.marker
            block["i"] = 1
        elif para.indent:
            block["i"] = para.indent
        if para.aside and para.kind != "h":
            block["q"] = 1
            block["i"] = 2 if para.kind == "li" else max(1, block.get("i", 0))
        if para.centred:
            block["a"] = "c"
        text, markup = self._render(runs, BOLD if para.kind == "h" else 0)
        block["t"] = text
        if markup:
            block["f"] = 1
        self.builder.add(block, size=para.size)

    def picture(self, stored: dict, region: _Region, alt: str) -> None:
        block = image_block(stored, alt)
        if region.turn:
            block["w"], block["h"], block["turn"] = stored["h"], stored["w"], 1
        top, bottom = region.box[1], region.box[3]
        if region.cuts and bottom > top:
            # Where the picture may be parted between two pages, in its own pixels.
            block["cut"] = [round((cut - top) / (bottom - top) * stored["h"]) for cut in region.cuts
                            if top < cut < bottom]
        self.builder.add(block)


def _margin(box: Box, inked: list[Box]) -> Box:
    """A box with a little space round it, but none of the words next to it."""
    x0, y0, x1, y1 = box
    top = left = bottom = right = _MARGIN
    for a0, b0, a1, b1 in inked:
        if _within((a0, b0, a1, b1), box):
            continue
        if min(a1, x1) - max(a0, x0) > 0:
            if (b0 + b1) / 2 < y0:
                top = min(top, max(0.0, y0 - b1))
            elif (b0 + b1) / 2 > y1:
                bottom = min(bottom, max(0.0, b0 - y1))
        if min(b1, y1) - max(b0, y0) > 0:
            if (a0 + a1) / 2 < x0:
                left = min(left, max(0.0, x0 - a1))
            elif (a0 + a1) / 2 > x1:
                right = min(right, max(0.0, a0 - x1))
    return x0 - left, y0 - top, x1 + right, y1 + bottom


def _drawings(pages: list[_Page]) -> list[Drawing]:
    wanted = []
    for page in pages:
        for region in page.regions:
            x0, y0, x1, y1 = _margin(region.box, [] if page.whole else page.inked)
            sheet = region.half or page.shown
            region.box = (max(sheet[0], x0), max(sheet[1], y0), min(sheet[2], x1), min(sheet[3], y1))
            across = max(1.0, region.box[2] - region.box[0]) / 72
            down = max(1.0, region.box[3] - region.box[1]) / 72
            # A small page is drawn finer and a poster coarser: what counts
            # is the width of the column it is shown in.
            dpi = max(_DRAW, _WIDE / (down if region.turn else across)) if page.whole else _DRAW
            dpi = max(8, int(min(dpi, 300, _WIDEST / across, _TALLEST / down)))
            wanted.append(Drawing(page.number, region.box, dpi, region.lossless))
    return wanted


def _file_names(outline: list[dict]) -> bool:
    """Whether the outline only lists the files the pages were put together from."""
    names = Counter(re.sub(r"\d{3,}", "0", entry["t"].strip()) for entry in outline
                    if re.fullmatch(r"\S*\d{3}\S*", entry["t"].strip()))
    return len(outline) >= _MIN_TITLES and bool(names) and names.most_common(1)[0][1] >= 0.8 * len(outline)


def _contents(pages: list[_Page], outline: list[dict], builder: BookBuilder) -> list[dict]:
    """The outline as declared contents; the pages themselves when nothing else will do."""
    declared = [{"t": entry["t"], "d": entry["d"], "name": "page" if entry["page"] else "",
                 "fragment": "entry%d" % index} for index, entry in enumerate(outline)]
    titles = sum(1 for _, level, _ in builder.headings if level <= 6)
    if len({entry["page"] for entry in outline if entry["page"]}) < _MIN_TITLES and titles < _MIN_TITLES \
            and len(pages) > _CONTENTS_FROM:
        return [{"t": "Page %d" % number, "d": 0, "name": "page", "fragment": str(number)}
                for number in range(1, len(pages) + 1, _CONTENTS_STEP)]
    return declared


def _chapter_depth(outline: list[dict]) -> int:
    """How deep in the outline its chapters are: a lone entry above them is the book."""
    depths = Counter(entry["d"] for entry in outline)
    return next((depth for depth in sorted(depths) if depths[depth] >= _MIN_TITLES), 0)


def convert(path: str, out_dir: str) -> Book:
    """Read the whole file; its pictures go to `<out_dir>/img/`."""
    info = poppler.info(path, boxes=True)
    folder = os.path.join(out_dir, "img")
    mask = os.umask(0o077)
    try:
        os.makedirs(folder, exist_ok=True)
    finally:
        os.umask(mask)
    # Beside the pictures, so that whatever a conversion cut short leaves
    # behind goes with them.
    with tempfile.TemporaryDirectory(prefix=".making-", dir=folder) as scratch:
        pages, outline = _pages(path, info, scratch)
        told = {page.number: page.lines for page in pages if not page.whole}
        body = layout.body_size(told.values())
        layout.drop_furniture(told, body)
        _look(path, pages, body, scratch)
        _look_whole(path, pages, info, scratch)
        setting = Setting([page.lines for page in pages if not page.whole], body)
        for page in pages:
            if page.whole:
                page.items = list(range(len(page.regions)))
                continue
            _cut_tables(page, setting)
            page.items = layout.paragraphs_of(page.lines, setting, [region.box for region in page.regions])
            for item in page.items:
                if isinstance(item, Para):
                    item.aside = any(_within(item.box, panel) for panel in page.panels) \
                        or layout.is_quoted(item, setting)
        _join(pages, setting)
        _unlist(pages)
        named = _match_outline(pages, outline)
        for page in pages:
            for item in page.items:
                if isinstance(item, Para) and id(item) in named and item.kind != "h":
                    item.runs = [[item.marker + " ", 0, ""]] * bool(item.marker) + item.runs
                    item.kind = "h"
        _mend_capitals(pages)
        _join_numbers(pages)
        _levels(pages, body)
        title = _title(info.title, path, scratch)
        writer = _write(path, pages, outline, named, setting, out_dir, scratch)
    builder = writer.builder
    if not builder.blocks:
        raise ReaderError("corrupt", _NOTHING)
    builder.finish()
    authors = _authors(info.author)
    contents = build_toc(_contents(pages, outline, builder), builder, title)
    return Book(title, display_author(authors), "", list(builder.sections), contents, builder.blocks, authors)


def _write(path: str, pages: list[_Page], outline: list[dict], named: dict[int, tuple[int, int]],
           setting: Setting, out_dir: str, scratch: str) -> _Writer:
    writer = _Writer(setting)
    builder = writer.builder
    pictures = Pictures(out_dir)
    drawn = (data for _, data in poppler.draw(path, _drawings(pages), scratch))
    chapter = _chapter_depth(outline)
    unnamed: dict[int, list[int]] = {}
    matched = {index for index, _ in named.values()}
    for index, entry in enumerate(outline):
        if index not in matched:
            unnamed.setdefault(entry["page"], []).append(index)
    outlined = len({entry["page"] for entry in outline if entry["page"]}) >= _MIN_TITLES
    builder.begin_section("0")
    for page in pages:
        for index in unnamed.get(page.number, ()):
            if outlined and outline[index]["d"] <= chapter:
                builder.begin_section("entry%d" % index)
            builder.anchor("entry%d" % index, "page")
        builder.anchor(str(page.number), "page")
        # Every picture is taken in turn, whether or not it is then shown.
        stored = [pictures.store(images.turn_jpeg(next(drawn, b""), region.turn)) for region in page.regions]
        for item in page.items:
            if not isinstance(item, Para):
                if stored[item] is not None:
                    writer.picture(stored[item], page.regions[item], "Page %d" % page.number)
                continue
            index, depth = named.get(id(item), (-1, 0))
            if index >= 0:
                if outlined and depth <= chapter:
                    builder.begin_section("entry%d" % index)
                builder.anchor("entry%d" % index, "page")
            elif not outlined and item.kind == "h" and item.indent == 1:
                builder.begin_section("title%d" % len(builder.blocks))
            writer.para(item)
    return writer
