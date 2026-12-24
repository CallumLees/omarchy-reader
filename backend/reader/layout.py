"""From text placed on a page to paragraphs that can be set again.

A PDF says where each run of letters goes and nothing about what it is. Here
runs become lines, lines become paragraphs, headings, list items, listings
and tables in the order they are read, and the furniture of the page - its
number and running heads - is left out.

The order text is written in the file is trusted where the page itself does
not contradict it: whoever made the file nearly always wrote it in reading
order, and no measuring of white space does better. Coordinates are points
from the top left of the page.
"""

from __future__ import annotations

import html
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field, replace

from .blocks import BOLD, ITALIC, SUB, SUPER, clean, ends_like_prose
from .poppler import Page, Span

Box = tuple[float, float, float, float]

_TOKEN = re.compile(r'<(/?)(b|i|a)(?:\s+href="([^"]*)")?[^>]*>|([^<]+)|<')
_PAGE_LINK = re.compile(r"[^:/]*\.html#(\d+)")
_LINKED = re.compile(r"(\s*)(\S(?:.*?\S)?)([\s.,;:]*)", re.S)
_WEB_LINK = re.compile(r"(?:https?://|mailto:)\S+", re.I)
_MONO = re.compile(r"cour|mono|consol|typewriter|menlo|fixed|lettergothic|sftt|cmtt|andale|inconsol", re.I)
# Bold faces that go by another name, or by a printer's code.
_HEAVY = re.compile(r"[-,]\w*?(?:bold|black|heavy|demi|medi(?!um))|^(?:cm|sf)(?:ss)?bx", re.I)
_DINGBATS = re.compile(r"dingbats|wingdings|webdings", re.I)
_MATH = re.compile(r"cmmi|cmsy|cmex|msam|msbm|math|symbolmt|mtextra|euclid", re.I)

# Glyphs of the symbol fonts that serve as bullets, and what is shown instead.
_BULLETS = "•‣◦▪■□●○◆◇➤➢➔➜►▶⁃∙·❖"
_BULLET = re.compile(r"\s*([%s*]|[–—-](?=\s))\s*" % re.escape(_BULLETS))
_NUMBER = re.compile(r"\s*(\(?(?:\d{1,3}|[a-z]|[ivx]{1,5})[.)])\s+(?=\S)", re.I)
# "M. Minkoff", which may as well be the thirteenth entry of a list.
_INITIAL = re.compile(r"\s*[A-Z]\.\s+[A-Z&]")
_LEADERS = re.compile(r"\s*(?:[.·…]\s?){4,}\s*")
_ONLY_LEADERS = re.compile(r"[\s.·…_]*(?:[.·…_]\s?){4,}\s*")
_CAPTION = re.compile(r"\s*(?:fig(?:ure|\.)?|table|plate|diagram|illustration|listing|chart|photo|map)\b"
                      r"[\s.]*[\dA-Z]", re.I)
# What stands beside a line of a program to explain it.
_REMARK = re.compile(r"//|/\*|#|--|;|%")
_WIDE_GAP = re.compile(r"\s{2,}")
_ADDRESS = re.compile(r"@|://|^\s*[\w-]+(?:[./][\w-]+)+[./]?\s*$")
_CONTINUES = re.compile(r"[(\[]?(?:continue[sd]|cont[’'.]d?)(?: (?:on|from) .{1,20})?[)\]]?\.?", re.I)
_TWO_ENTRIES = re.compile(r"[^\W\d_]{2,}\W*\s\d{1,4}\s+(?:\d+\s+)?[^\W\d_]")
# "2.1 RELATED WORK": numbered, and in capitals.
_SECTION = re.compile(r"(?:\d{1,2}(?:\.\d{1,2}){0,3}|[A-Z])\.?\s+[^\W\d_]{4,}[^=<>]{0,80}")
_PART = re.compile(r"(?:chapter|part|section|appendix|book|lesson|unit)\s+(?:\d+|[ivxlc]+)\b\W*$", re.I)
_SIGNS = re.compile(r"[√∑∏∫∈≤≥±×÷≈≠∞∂∇]")
_WORD = re.compile(r"[^\W\d_]+(?:[-‐][^\W\d_]+)*")
_ROMAN = re.compile(r"[ivxlc]+", re.I)
_COUNTERS = re.compile(r"\b[ivxlc]+\b|\d+")
_HYPHENS = "-‐\xad"
# A stop with the next word right behind it; the marks between them may be tags.
_CROWDED = re.compile(r"(?<=[^\W_]{2})(?<!&lt)(?<!&gt)(?<!&amp)(?<!&quot)"
                      r"([.?!:;,][”’]?(?:</[bi]>)*)(?=(?:</?[bi]>|[“‘])*[^\W\d_]{2})")
_FULL_STOP = re.compile(r"[^\W\d_]{2}[.?!][”’]?(?:</?[bi]>)*( *)(?=(?:</?[bi]>|[“‘])*[A-Z][a-z])")
_HUMP = re.compile(r"(?<=[a-z])(?=[A-Z][a-z])")
_HUMPED = re.compile(r"\b[A-Za-z][a-z]+(?:[A-Z][a-z]+)+\b")
_NAME = re.compile(r"\S*(?:www\.|://|@)\S*|[^\s<>]+\.[a-z]\S*")
_CLOSERS = "\"'”’»)]"

# A row's edges on the page are looked at this far in for running heads.
_EDGE_ROWS = 4
_REPEATS = 3


@dataclass(slots=True)
class Line:
    """Text on one line in one place. `runs` are `[text, flags, href]`."""

    x0: float
    y0: float
    x1: float
    y1: float
    size: float
    runs: list[list]
    bold: bool = False
    mono: bool = False
    # How much of the line is set in a font of mathematical signs.
    math: float = 0.0
    # The typeface, without its weight or slope.
    face: str = ""

    @property
    def text(self) -> str:
        return "".join(run[0] for run in self.runs)

    @property
    def box(self) -> Box:
        return self.x0, self.y0, self.x1, self.y1

    @property
    def height(self) -> float:
        return self.y1 - self.y0


@dataclass(slots=True)
class Table:
    """Lines that stand in rows and columns."""

    lines: list[Line]

    @property
    def box(self) -> Box:
        return around(line.box for line in self.lines)


@dataclass(slots=True)
class Para:
    """One piece of the text as it will be shown. `kind` is a block's kind."""

    kind: str
    lines: list[Line]
    size: float
    marker: str = ""
    centred: bool = False
    indent: int = 0
    # Stands in a panel or a frame beside the text.
    aside: bool = False
    # Whether the last line runs to the edge of its column, as it does when
    # the paragraph goes on elsewhere.
    full: bool = False
    runs: list[list] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "".join(run[0] for run in self.runs)

    @property
    def box(self) -> Box:
        return around(line.box for line in self.lines)

    @property
    def bold(self) -> bool:
        return bool(self.lines) and all(line.bold for line in self.lines)


def around(boxes: Iterable[Box]) -> Box:
    boxes = list(boxes)
    return (min(box[0] for box in boxes), min(box[1] for box in boxes),
            max(box[2] for box in boxes), max(box[3] for box in boxes))


def _shared(low: float, high: float, other_low: float, other_high: float) -> float:
    """How much two stretches have in common; negative is the gap between them."""
    return min(high, other_high) - max(low, other_low)


def is_caption(text: str) -> bool:
    return _CAPTION.match(text) is not None


# ---------------------------------------------------------------- lines


def _runs(markup: str) -> list[list]:
    runs: list[list] = []
    flags = 0
    href = ""
    for closing, tag, target, text in _TOKEN.findall(markup):
        if text:
            runs.append([clean(_closed_up(html.unescape(text))).replace("\n", " "), flags, href])
        elif tag == "a":
            href = "" if closing else _href(html.unescape(target))
        elif tag:
            bit = BOLD if tag == "b" else ITALIC
            flags = flags & ~bit if closing else flags | bit
    out: list[list] = []
    for text, bits, link in runs:
        # A link is over whole words, with the blanks and stops around them.
        core = _LINKED.fullmatch(text) if link else None
        if core is None:
            out.append([text, bits, link])
            continue
        before, kept, after = core.groups()
        if kept.endswith(")") and "(" not in kept:
            kept, after = kept[:-1], ")" + after
        out.extend([part, bits, target] for part, target in ((before, ""), (kept, link), (after, "")) if part)
    return out


def _closed_up(text: str) -> str:
    """Words in capitals set wide apart, "O F   T H E   E N D", as words again.
    Only where the gaps between them can be told from those within them."""
    words = [word.split() for word in _WIDE_GAP.split(text.strip())]
    pieces = [piece for word in words for piece in word]
    if len(words) < 2 or len(pieces) < 5 or sum(map(len, pieces)) > 1.6 * len(pieces) or text.upper() != text \
            or sum(1 for piece in pieces if piece.isalpha()) < 0.8 * len(pieces):
        return text
    start = " " if text[:1].isspace() else ""
    return start + " ".join("".join(word) for word in words) + (" " if text[-1:].isspace() else "")


def _href(target: str) -> str:
    """A web address as it is, a link inside the document as "page:N", else nothing."""
    page = _PAGE_LINK.fullmatch(target)
    if page:
        return "page:" + page.group(1)
    return target if _WEB_LINK.fullmatch(target) else ""


class _Growing:
    """A line as its spans are added."""

    def __init__(self) -> None:
        self.pieces: list[tuple[Box, float, str, list[list]]] = []

    def add(self, box: Box, size: float, family: str, runs: list[list]) -> None:
        self.pieces.append((box, size, family, runs))

    @property
    def main(self) -> tuple[Box, float, str, list[list]]:
        """The piece that holds most of the text."""
        return max(self.pieces, key=lambda piece: (sum(len(run[0].strip()) for run in piece[3]) > 2, piece[1]))

    @property
    def text(self) -> str:
        return "".join(run[0] for piece in self.pieces for run in piece[3])

    def finish(self) -> Line:
        letters: Counter = Counter()
        faces: Counter = Counter()
        mono = math = bold = total = 0
        for _, size, family, runs in self.pieces:
            for text, flags, _ in runs:
                count = len(text.strip())
                letters[size] += count
                faces[_face(family)] += count
                total += count
                mono += count if _MONO.search(family) else 0
                math += count if _MATH.search(family) else 0
                bold += count if flags & BOLD else 0
        size = letters.most_common(1)[0][0]
        body = around(box for box, each, _, _ in self.pieces if each == size)
        line: list[list] = []
        for box, each, _, runs in self.pieces:
            raised = 0
            if each <= 0.8 * size and len(self.pieces) > 1:
                middle, own = (body[1] + body[3]) / 2, (box[1] + box[3]) / 2
                shift = 0.08 * size
                raised = SUPER if own < middle - shift else SUB if own > middle + shift else 0
            for text, flags, href in runs:
                if line and line[-1][1] == flags | raised and line[-1][2] == href:
                    line[-1][0] += text
                else:
                    line.append([text, flags | raised, href])
        left = min(box[0] for box, *_ in self.pieces)
        right = max(box[2] for box, *_ in self.pieces)
        return Line(left, body[1], right, body[3], size, line, bold >= 0.95 * total,
                    mono >= 0.8 * total, math / max(1, total), faces.most_common(1)[0][0])


def _face(family: str) -> str:
    return re.split(r"[-,]", family, maxsplit=1)[0].casefold()


def _left_end(span: Span, text: str) -> float:
    """Where a span's first letter starts: programs are often set in with blanks."""
    blanks = len(text) - len(text.lstrip())
    return span.x0 + (span.x1 - span.x0) * blanks / len(text) if blanks >= 2 else span.x0


def _right_end(span: Span, text: str) -> float:
    """Where a span's last letter ends: blanks after it can reach far beyond the page."""
    kept = text.rstrip()
    if len(text) - len(kept) <= 2:
        return span.x1
    return span.x0 + (span.x1 - span.x0) * len(kept) / len(text)


def space_stops(pages: list[Page]) -> None:
    """Put the blank back after every stop, in a document set so tight that many
    of them seem to have none: "gone.The next"."""
    spans = [span for page in pages for span in page.spans if not _MONO.search(span.font.family)]
    blanks = Counter(bool(blank) for span in spans for blank in _FULL_STOP.findall(span.markup))
    if blanks[False] < 20 or blanks[False] < 0.1 * blanks[True]:
        return
    for span in spans:
        names = [name.span() for name in _NAME.finditer(span.markup)]
        span.markup = _CROWDED.sub(lambda stop: stop.group() if any(a <= stop.start() < b for a, b in names)
                                   else stop.group() + " ", span.markup)
    # "NewYork", where it says "New York" elsewhere.
    text = " ".join(span.markup for span in spans)
    parted = {}
    for joined, count in Counter(_HUMPED.findall(text)).items():
        words = _HUMP.sub(" ", joined)
        if text.count(words) > count:
            parted[joined] = words
    for span in spans:
        span.markup = _HUMPED.sub(lambda word: parted.get(word.group(), word.group()), span.markup)


def boxes_of(page: Page) -> list[Box]:
    """Where there is text on a page, whatever it says."""
    boxes = []
    for span in page.spans:
        text = "".join(run[0] for run in _runs(span.markup))
        if text.strip():
            boxes.append((span.x0, span.y0, _right_end(span, text), span.y1))
    return boxes


def lines_of(page: Page, shown: Box | None = None) -> list[Line]:
    """The lines of a page, in the order the file writes them."""
    left, top, right, bottom = shown or (0.0, 0.0, page.width, page.height)
    lines: list[_Growing] = []
    growing = _Growing()
    space = False
    recent: list[tuple[str, float, float]] = []

    def close() -> None:
        nonlocal growing
        if growing.pieces:
            lines.append(growing)
            growing = _Growing()

    for span in page.spans:
        runs = _runs(span.markup)
        text = "".join(run[0] for run in runs)
        if not text.strip():
            space = True
            continue
        x0, x1 = _left_end(span, text), _right_end(span, text)
        if x0 > span.x0:
            # Counted into the place, the blanks are no longer in the words.
            while not runs[0][0].strip():
                runs.pop(0)
            runs[0][0] = runs[0][0].lstrip()
            text = text.lstrip()
            space = True
        middle = (span.y0 + span.y1) / 2
        if not (left - 1 <= (x0 + min(x1, right)) / 2 <= right + 1 and top - 1 <= middle <= bottom + 1):
            continue
        if x1 <= x0 or span.y1 <= span.y0:
            continue
        # Bold made by printing the same words twice, a hair apart.
        if any(text == other and abs(x0 - x) < 1.5 and abs(span.y0 - y) < 1.5 for other, x, y in recent):
            continue
        recent = recent[-5:] + [(text, x0, span.y0)]
        if len(text.strip()) == 1 and text.strip() in "nlqouv" and _DINGBATS.search(span.font.family):
            runs = [["•", 0, ""]]
            text = "•"
        # Where it is marked which words are bold, the font is only that of the first.
        if _HEAVY.search(span.font.family) and "<b>" not in span.markup:
            runs = [[words, flags | BOLD, href] for words, flags, href in runs]
        size = span.font.size or 10.0
        box = (x0, span.y0, x1, span.y1)
        if growing.pieces:
            main, main_size, _, _ = growing.main
            em = min(size, main_size) if min(size, main_size) > 3 else 10.0
            gap = x0 - growing.pieces[-1][0][2]
            level = _shared(span.y0, span.y1, main[1], main[3]) \
                >= 0.45 * min(span.y1 - span.y0, main[3] - main[1])
            if not level and (size <= 0.8 * main_size or _MATH.search(span.font.family)):
                level = abs(middle - (main[1] + main[3]) / 2) < 0.9 * main_size
            said = growing.text
            reach = 4.5 * em if _is_marker(said) else 0.9 * em
            if level and -0.6 * em <= gap <= reach:
                apart = gap > 0.15 * em or space
                if apart and not said[-1:].isspace() and not text[0].isspace():
                    runs.insert(0, [" ", 0 if runs[0][2] else runs[0][1], ""])
                growing.add(box, size, span.font.family, runs)
                space = False
                continue
        close()
        growing.add(box, size, span.font.family, runs)
        space = False
    close()
    return [line.finish() for line in _threaded(lines)]


def _heads_column(number: int, parts: list[_Growing]) -> bool:
    """Whether a piece starts where those above or under it do, as a line in a
    narrow margin does and a word within a line does not."""
    x0, y0, _, y1 = parts[number].pieces[0][0]
    return sum(1 for other, part in enumerate(parts) if other != number
               and abs(part.pieces[0][0][0] - x0) < 1.5 and abs(part.pieces[0][0][1] - y0) < 5 * (y1 - y0)) >= 2


def _threaded(parts: list[_Growing]) -> list[_Growing]:
    """Put pieces of a line that are written apart back where they stand.

    Some programs write a page one typeface at a time: all of its plain words,
    then the bold ones and the links, each into the gap left for it.
    """
    levels: dict[int, list[int]] = {}
    for number, part in enumerate(parts):
        box = part.pieces[0][0]
        levels.setdefault(int((box[1] + box[3]) / 12), []).append(number)
    follows: dict[int, tuple[float, int]] = {}
    for number, part in enumerate(parts):
        end, em = part.pieces[-1][0], part.main[1]
        level = int((end[1] + end[3]) / 12)
        marker = len(part.pieces) == 1 and _is_marker(part.text)
        reach = 4.5 * em if marker else 0.4 * em
        nearest = None
        for other in (each for near in (level - 1, level, level + 1) for each in levels.get(near, ())):
            start = parts[other].pieces[0][0]
            if other == number or _shared(start[1], start[3], end[1], end[3]) \
                    < 0.5 * min(start[3] - start[1], end[3] - end[1]):
                continue
            gap = start[0] - end[2]
            if -0.35 * em <= gap <= reach and start[0] > part.pieces[0][0][0] \
                    and (nearest is None or abs(gap) < abs(nearest[0])):
                nearest = gap, other
        if nearest and nearest[0] > 0.1 * em and not marker and _heads_column(nearest[1], parts):
            continue
        # Of those written one after the other it is known already.
        if nearest and nearest[1] != number + 1 \
                and (nearest[1] not in follows or abs(nearest[0]) < abs(follows[nearest[1]][0])):
            follows[nearest[1]] = nearest[0], number
    if not follows:
        return parts
    after = {number: other for other, (_, number) in follows.items()}
    threads = []
    for number in range(len(parts)):
        if number in follows:
            continue
        thread = [number]
        while thread[-1] in after:
            thread.append(after[thread[-1]])
        whole = parts[number]
        for other in thread[1:]:
            gap = follows[other][0]
            runs = parts[other].pieces[0][3]
            if gap > 0.15 * whole.main[1] and not whole.text[-1:].isspace() and not runs[0][0][:1].isspace():
                runs.insert(0, [" ", runs[0][1] if not runs[0][2] else 0, ""])
        # It is read where most of it is written.
        place = max(thread, key=lambda each: len(parts[each].text))
        for other in thread[1:]:
            whole.pieces.extend(parts[other].pieces)
        threads.append((place, whole))
    threads.sort(key=lambda thread: thread[0])
    return [whole for _, whole in threads]


def _is_marker(text: str) -> bool:
    """Whether text is nothing but the bullet or number in front of an item."""
    text = text.strip()
    return len(text) <= 6 and (_BULLET.fullmatch(text + " ") is not None
                               or _NUMBER.match(text + " x") is not None
                               or re.fullmatch(r"\d+(?:\.\d+)+\.?", text) is not None)


# ---------------------------------------------------------------- furniture


def _page_rows(lines: list[Line]) -> list[list[Line]]:
    """The lines of a page as rows across the whole of it, from the top."""
    rows: list[list[Line]] = []
    for line in sorted(lines, key=lambda line: (line.y0 + line.y1) / 2):
        if rows:
            last = rows[-1][-1]
            if _shared(line.y0, line.y1, last.y0, last.y1) >= 0.5 * min(line.height, last.height):
                rows[-1].append(line)
                continue
        rows.append([line])
    for row in rows:
        row.sort(key=lambda line: line.x0)
    return rows


def _number_in(text: str) -> list[int]:
    """The numbers a running head may carry: at its very start and its very end."""
    words = text.split()
    found = []
    for word in {words[0], words[-1]} if words else ():
        digits = word.strip("|–—-·•[]().")
        if digits.isdigit() and len(digits) <= 5:
            found.append(int(digits))
    return found


def drop_furniture(pages: dict[int, list[Line]], body: float) -> None:
    """Remove running heads, running feet and page numbers from every page.

    They are the lines nearest the edges that say the same on page after
    page, numbers aside, or that carry the number of the page.
    """
    edges: dict[int, list[list[list[Line]]]] = {}
    seen: dict[str, list[float]] = {}
    said: Counter = Counter()
    offsets: Counter = Counter()
    for number, lines in pages.items():
        rows = _page_rows(lines)
        edges[number] = [rows[:_EDGE_ROWS], rows[::-1][:_EDGE_ROWS]]
        offered = set()
        for row in {id(row): row for side in edges[number] for row in side}.values():
            text = " ".join(line.text.strip() for line in row)
            seen.setdefault(_COUNTERS.sub("#", text.casefold()), []).append(row[0].y0)
            said[text] += 1
            offered.update(number - value for value in _number_in(text))
        offsets.update(offered)
    offset, support = offsets.most_common(1)[0] if offsets else (0, 0)
    numbered = support >= max(_REPEATS, 0.3 * len(pages))

    def furniture(number: int, row: list[Line]) -> bool:
        text = " ".join(line.text.strip() for line in row)
        size = max(line.size for line in row)
        if numbered and len(text) < 120 and number - offset in _number_in(text):
            alone = len(text.split()) == 1
            if alone or size <= 1.5 * body:
                return True
        places = seen[_COUNTERS.sub("#", text.casefold())]
        repeats = sum(1 for place in places if abs(place - row[0].y0) < 5)
        if _ROMAN.fullmatch(text) and len(text) <= 7 and size <= 1.2 * body and len(pages) > _REPEATS:
            return True
        if said[text] == 1 and (size > 1.2 * body or _PART.match(text)):
            # "Chapter 1", "Chapter 2": alike but for their numbers, and titles.
            return False
        # The title every chapter opens with ("Exercises") is not one.
        return repeats >= (_REPEATS if size <= 1.2 * body else max(_REPEATS, 0.2 * len(pages)))

    for number, sides in edges.items():
        gone: set[int] = set()
        for side in sides:
            for row in side:
                if not furniture(number, row):
                    break
                gone.update(id(line) for line in row)
        if gone:
            pages[number][:] = [line for line in pages[number] if id(line) not in gone]


def body_size(pages: Iterable[list[Line]]) -> float:
    """The size most of the text is set in."""
    weight: Counter = Counter()
    for lines in pages:
        for line in lines:
            if not line.mono:
                weight[round(line.size * 2) / 2] += len(line.text)
    return weight.most_common(1)[0][0] if weight else 10.0


def turned(page: Page) -> int:
    """Which way a page set sideways has to be turned to be read: 1 to the
    right, -1 to the left; 0 when it is upright. Such text has no width."""
    total = sideways = up = down = 0
    before = None
    for span in page.spans:
        size = len(span.markup.strip())
        total += size
        if span.x1 - span.x0 > 0.5 or size < 2:
            before = None
            continue
        sideways += size
        if before is not None and abs(span.x0 - before.x0) < 1:
            up += span.y0 < before.y0
            down += span.y0 > before.y0
        before = span
    if sideways < 40 or sideways < 0.8 * total:
        return 0
    return 1 if up >= down else -1


def readable(text: str) -> bool:
    """Whether what a page's fonts say its letters are can be believed.

    A font need not say what its glyphs mean, or may say it wrongly; what
    comes out is then symbols, or a cipher.
    """
    solid = [char for char in _LEADERS.sub(" ", text) if not char.isspace()]
    if not solid:
        return False
    strange = sum(1 for char in solid if char == "�" or "" <= char <= "")
    if strange > 0.15 * len(solid):
        return False
    latin = [char for char in solid if char.isascii() and char.isalpha()]
    if len(latin) >= 200 and len(latin) > 0.6 * len(solid):
        return sum(1 for char in latin if char in "aeiouyAEIOUY") >= 0.2 * len(latin)
    # A cipher that moves letters among digits and signs leaves few of them.
    return len(solid) < 300 or sum(1 for char in solid if char.isalnum()) >= 0.45 * len(solid)


# ---------------------------------------------------------------- order


def _same_row(line: Line, other: Line) -> bool:
    return _shared(line.y0, line.y1, other.y0, other.y1) >= 0.5 * min(line.height, other.height)


def _without_leaders(lines: list[Line]) -> list[Line]:
    """Drop rows of dots written apart from the title and number they join."""
    lines = [line for line in lines if not _CONTINUES.fullmatch(line.text.strip())]
    dots = [line for line in lines if _ONLY_LEADERS.fullmatch(line.text)]
    if not dots:
        return lines
    return [line for line in lines
            if not any(line is dot or line.x0 >= dot.x0 and _page_number(line.text) and _same_row(line, dot)
                       for dot in dots)]


def _page_number(text: str) -> bool:
    text = text.strip()
    return text.isdigit() and len(text) <= 4 or len(text) <= 7 and _ROMAN.fullmatch(text) is not None


def _contents_page(lines: list[Line], setting: Setting) -> list[Para] | None:
    """A printed table of contents, one entry a paragraph; None for any other page.

    Its lines each end with a page number, and the numbers only go up.
    """
    rows = _page_rows(lines)
    numbers = []
    for row in rows:
        last = row[-1].text.split()
        if last and last[-1].isdigit() and len(last[-1]) <= 4 and (len(row) > 1 or len(last) > 1):
            numbers.append(int(last[-1]))
    if len(numbers) < 8 or len(numbers) < 0.6 * len(rows):
        return None
    if sum(1 for row in rows if _TWO_ENTRIES.search(" ".join(line.text for line in row))) > 0.4 * len(rows):
        # Two columns of them side by side.
        return None
    if sum(1 for a, b in zip(numbers, numbers[1:]) if b >= a) < 0.9 * (len(numbers) - 1):
        return None
    left = min(line.x0 for line in lines)
    out = []
    for row in rows:
        runs: list[list] = []
        for line in row:
            runs.extend([["  ", 0, ""]] * bool(runs) + [list(run) for run in line.runs])
        text = "".join(run[0] for run in runs)
        for run in runs:
            run[0] = _LEADERS.sub("  ", run[0])
        number = text.split()[-1]
        if number.isdigit() and runs[-1][0].rstrip().endswith(number):
            runs[-1][0] = runs[-1][0].rstrip()[:-len(number)].rstrip() + " … " + number
        size = max(row, key=lambda line: len(line.text)).size
        para = Para("p", row, size, runs=[[text, flags & ~setting.plain, href] for text, flags, href in runs])
        if not number.isdigit() and _is_title(para, setting):
            para.kind = "h"
        else:
            para.indent = min(3, max(0, round((row[0].x0 - left) / (1.8 * size))))
        out.append(para)
    return out


def tables(lines: list[Line], setting: Setting) -> list[Table]:
    """The tables on a page that no lines are drawn round.

    They are shown as printed. Which words make up a cell can only be guessed
    at, and a wrong guess puts a figure under the wrong heading.
    """
    lines = _without_leaders(lines)
    if _contents_page(lines, setting) is not None:
        return []
    # Looking for them joins lines, and these are still wanted as they are.
    copies = [replace(line) for line in _in_order(lines)]
    own = {id(copy): line for copy, line in zip(copies, _in_order(lines))}
    found = [Table([own[id(line)] for line in item.lines]) for item in _tables(copies) if isinstance(item, Table)]
    return _whole_tables(found, lines)


def _whole_tables(found: list[Table], lines: list[Line]) -> list[Table]:
    """Add what goes on from a table's last cells, and make one of two that a
    row or two apart from the rest had parted."""
    whole: list[Table] = []
    for table in sorted(found, key=lambda table: table.box[1]):
        starts = {round(line.x0) for line in table.lines}
        size = Counter(line.size for line in table.lines).most_common(1)[0][0]
        for step in (1, -1):
            # Cells of more than one line, above its first full row and below its last.
            edge = max(table.lines, key=lambda line: step * line.y0)
            for line in sorted(lines, key=lambda line: step * line.y0):
                if 0 < step * (line.y0 - edge.y0) < 1.5 * size and abs(line.size - size) < 0.5 \
                        and line.x0 > table.box[0] + 2 * size \
                        and (any(abs(line.x0 - x) <= 1.5 for x in starts)
                             or any(abs(line.x0 - x) <= size for x in starts) and line.x1 <= table.box[2] + size):
                    table.lines.append(line)
                    edge = line
        last = next((other for other in reversed(whole)
                     if _shared(other.box[0], other.box[2], table.box[0], table.box[2])
                     > 0.6 * min(other.box[2] - other.box[0], table.box[2] - table.box[0])), None)
        if last is not None and -size < table.box[1] - last.box[3] < 6 * size:
            shared = starts & {round(line.x0) for line in last.lines}
            between = [line for line in lines if last.box[3] - 1 < (line.y0 + line.y1) / 2 < table.box[1] + 1
                       and _shared(line.x0, line.x1, table.box[0], table.box[2]) > 0]
            if len(shared) >= 2 and all(any(abs(line.x0 - x) <= 1.5 for x in starts)
                                        or line.x0 > table.box[0] + 2 * size for line in between) \
                    and not any(is_caption(line.text) or len(line.text) > 80 for line in between):
                last.lines.extend(between + table.lines)
                continue
        whole.append(table)
    return whole


def _in_order(lines: list[Line]) -> list[Line]:
    """The lines as written, or by their place on the page when that makes no sense."""
    steps = sane = 0
    for line, following in zip(lines, lines[1:]):
        steps += 1
        if _same_row(line, following):
            sane += following.x0 >= line.x0
        else:
            sane += 0 < following.y0 - line.y0 < 6 * max(line.size, following.size)
    if steps < 6 or sane >= 0.5 * steps:
        return lines
    return [line for row in _page_rows(lines) for line in row]


def _tables(lines: list[Line]) -> list[Line | Table]:
    """Find runs of rows whose cells stand in columns, and join what is no table."""
    rows: list[list[Line]] = []
    for line in lines:
        if rows and _same_row(rows[-1][-1], line) and line.x0 >= rows[-1][-1].x1 - 1:
            rows[-1].append(line)
        else:
            rows.append([line])
    out: list[Line | Table] = []
    index = 0
    while index < len(rows):
        end, columns = _table_end(rows, index)
        if not columns:
            out.extend(_rejoin(rows[index]))
            index += 1
            continue
        found = rows[index:end]
        if _is_list(found, columns):
            for row in found:
                out.extend(_rejoin(row))
            index = end
            continue
        cells = [[[line for line in row if _column(columns, line) == column] for column in range(len(columns))]
                 for row in found]
        if len(columns) == 2 and _numbered_pages(cells):
            for left, right in cells:
                left[-1].runs = left[-1].runs + [[" … " + right[0].text.strip(), 0, ""]]
                left[-1].x1 = right[0].x1
                out.extend(left)
            index = end
            continue
        long = [line for row in found for line in row if len(line.text) >= 25]
        count = sum(len(row) for row in found)
        if len(columns) <= 3 and len(long) >= 0.6 * count and len(found) >= 5:
            # Columns of running text, written straight across both.
            for column in range(len(columns)):
                out.extend(line for row in cells for line in row[column])
        else:
            out.append(Table([line for row in found for line in row]))
        index = end
    return out


def _is_list(rows: list[list[Line]], columns: list[list[float]]) -> bool:
    """Whether rows are the items of a list, set in from their marks or their
    names, or the lines of a program, and not those of a table."""
    lines = [line for row in rows for line in row]
    if sum(any(run[2].startswith("page:") for run in line.runs) for line in lines) >= 0.6 * len(lines):
        # A list of contents, with a link in every entry.
        return True
    if all(line.mono for line in lines):
        ends = [row[-1].text.strip() for row in rows if len(row) > 1]
        starts = [row[0].text.strip() for row in rows if row[0].text.strip().isdigit()]
        if sum(1 for end in ends if _REMARK.match(end)) >= 0.5 * len(ends) \
                or len(starts) >= 0.6 * len(rows) and all(int(b) - int(a) == 1 for a, b in zip(starts, starts[1:])):
            return True
    if len(columns) != 2:
        return False
    first = [row[0] for row in rows if _column(columns, row[0]) == 0]
    second = [line for row in rows for line in row if _column(columns, line) == 1]
    marks = {line.text.strip() for line in first}
    if all(_is_marker(mark) for mark in marks) or len(marks) == 1 and len(first) > 2 and len(marks.pop()) == 1:
        return True
    ends = [re.search(r"(?:^|\s)(\d{1,4})$", row[-1].text.strip()) for row in rows]
    pages = [int(end.group(1)) for end in ends if end]
    if len(rows) >= 4 and len(pages) >= 0.8 * len(rows) and pages == sorted(set(pages)) \
            and all(re.search(r"[^\W\d_]{3}", row[0].text) for row in rows):
        # Titles, each with the number of its page.
        return True
    # Lines as long as those of any text, one under another: references, a glossary.
    return sum(1 for line in second if len(line.text) >= 60) >= 0.4 * len(second)


def _numbered_pages(cells: list[list[list[Line]]]) -> bool:
    """Whether rows are titles with the numbers of their pages, which go up."""
    if not all(left and len(right) == 1 and right[0].text.strip().isdigit() for left, right in cells):
        return False
    numbers = [int(right[0].text) for _, right in cells]
    return numbers == sorted(numbers)


def _column(columns: list[list[float]], line: Line) -> int:
    return max(range(len(columns)), key=lambda n: _shared(line.x0, line.x1, *columns[n]))


def _table_end(rows: list[list[Line]], start: int) -> tuple[int, list[list[float]]]:
    """Where the table that begins at a row ends, and its columns; none when it is none."""
    if len(rows[start]) < 2:
        return start, []
    columns: list[list[float]] = [[line.x0, line.x1] for line in rows[start]]
    end = start + 1
    several = 1
    last = start
    while end < len(rows):
        row, above = rows[end], rows[end - 1]
        drop = row[0].y0 - max(line.y1 for line in above)
        if row[0].y0 <= above[0].y0 or drop > 2.2 * row[0].size \
                or len(row) < 3 and any(_LEADERS.search(line.text) for line in row):
            break
        grown = [list(column) for column in columns]
        fits = True
        for line in row:
            touched = [n for n, column in enumerate(grown) if _shared(line.x0, line.x1, *column) > 0]
            if len(touched) > 1:
                fits = False
                break
            if touched:
                column = grown[touched[0]]
                column[0], column[1] = min(column[0], line.x0), max(column[1], line.x1)
            else:
                grown.append([line.x0, line.x1])
        grown.sort()
        if not fits or any(b[0] <= a[1] for a, b in zip(grown, grown[1:])) or len(grown) > 12:
            break
        if len(row) == 1 and len(rows[last]) == 1 and end - last > 2:
            break
        columns = grown
        end += 1
        if len(row) > 1:
            several += 1
            last = end - 1
    end = last + 1
    if several < 3 or several * 2 < end - start:
        return start, []
    columns = [[line.x0, line.x1] for line in rows[start]]
    for row in rows[start + 1:end]:
        for line in row:
            touched = next((column for column in columns if _shared(line.x0, line.x1, *column) > 0), None)
            if touched is None:
                columns.append([line.x0, line.x1])
            else:
                touched[0], touched[1] = min(touched[0], line.x0), max(touched[1], line.x1)
    columns.sort()
    return end, columns


def _rejoin(row: list[Line]) -> list[Line]:
    """Pieces of one line that stand a little apart are still one line."""
    joined = [row[0]]
    for line in row[1:]:
        last = joined[-1]
        listed = last.mono and line.mono
        if (listed or line.x0 - last.x1 <= 4 * max(last.size, line.size)) \
                and abs(line.size - last.size) < 0.2 * last.size:
            letter = (line.x1 - line.x0) / max(1, len(line.text))
            blanks = max(1, round((line.x0 - last.x1) / letter)) if listed and letter > 0 else 2
            if len(line.text) > len(last.text):
                # The longer piece says how the line is set.
                last.y0, last.y1, last.size, last.face = line.y0, line.y1, line.size, line.face
            last.mono = last.mono and line.mono
            last.runs = last.runs + [[" " * blanks, 0, ""]] + line.runs
            last.x1 = line.x1
            last.bold = last.bold and line.bold
        else:
            joined.append(line)
    return joined


def _chunks(items: list[Line]) -> list[list[Line]]:
    """Runs of lines that follow one another down one column."""
    chunks: list[list[Line]] = []
    for item in items:
        if chunks:
            last = chunks[-1][-1]
            step = item.y0 - last.y1
            across = _shared(item.x0, item.x1, last.x0, last.x1)
            # Something written elsewhere may stand between the two.
            parted = step > 0.8 * min(item.size, last.size) and any(
                last.y1 < (other.y0 + other.y1) / 2 < item.y0 and _shared(other.x0, other.x1, last.x0, last.x1) > 0
                for other in items)
            if (item.y0 > last.y0 + 0.3 * last.height and step < 2.5 * max(item.size, last.size)
                    and across > 0 and not parted):
                chunks[-1].append(item)
                continue
        chunks.append([item])
    return chunks


def _reading_order(boxes: list[Box]) -> list[int]:
    """Positions of boxes, given in the file's order, in the order they are read.

    One above another in the same column comes first, and so does the left of
    two side by side; nothing else overrules the file.
    """

    def before(a: Box, b: Box) -> bool:
        across = _shared(a[0], a[2], b[0], b[2])
        down = _shared(a[1], a[3], b[1], b[3])
        if across > 0.1 * min(a[2] - a[0], b[2] - b[0]):
            return down <= 0.2 * min(a[3] - a[1], b[3] - b[1]) and a[1] < b[1]
        return down > 0.5 * min(a[3] - a[1], b[3] - b[1]) and a[0] < b[0]

    waiting = list(range(len(boxes)))
    if len(waiting) > 400:
        return waiting
    order = []
    while waiting:
        chosen = next((n for n in waiting
                       if not any(before(boxes[m], boxes[n]) for m in waiting if m != n)), None)
        if chosen is None:
            chosen = min(waiting, key=lambda n: (boxes[n][1], boxes[n][0]))
        waiting.remove(chosen)
        order.append(chosen)
    return order


# ---------------------------------------------------------------- paragraphs


class Setting:
    """How the document is set: what is normal for it, learnt from all of its pages."""

    def __init__(self, pages: Iterable[list[Line]], body: float) -> None:
        self.body = body
        pitches: dict[float, Counter] = {}
        self.words: Counter = Counter()
        bold = italic = total = 0
        for lines in pages:
            for line, following in zip(lines, lines[1:]):
                step = following.y1 - line.y1
                if abs(line.size - following.size) < 0.3 and 0.8 * line.size < step < 2.6 * line.size:
                    pitches.setdefault(round(line.size), Counter())[round(step * 2) / 2] += 1
            broken = False
            for line in lines:
                words = _WORD.findall(line.text)
                # The halves of a word cut in two are not words.
                whole = words[broken:]
                broken = line.text.rstrip()[-1:] in tuple(_HYPHENS)
                self.words.update(word.casefold() for word in (whole[:-1] if broken else whole))
                for text, flags, _ in line.runs:
                    total += len(text)
                    bold += len(text) if flags & BOLD else 0
                    italic += len(text) if flags & ITALIC else 0
        self._pitch = {size: _usual(counts) for size, counts in pitches.items()}
        # A document set in bold throughout says nothing by it.
        self.plain = (BOLD if bold > 0.6 * total else 0) | (ITALIC if italic > 0.6 * total else 0)

    def pitch(self, size: float) -> float:
        return self._pitch.get(round(size)) or 1.25 * size

    def emphatic(self, line: Line) -> bool:
        return line.bold and not self.plain & BOLD


def _usual(counts: Counter) -> float:
    """The usual step between lines: of the common ones the smallest, since the
    space between paragraphs is common too."""
    most = max(counts.values())
    return min(step for step, count in counts.items() if count >= 0.4 * most)


def _first_word(line: Line) -> float:
    text = line.text.strip()
    return (line.x1 - line.x0) * len(text.split(" ", 1)[0]) / max(1, len(text))


def _ends_sentence(text: str) -> bool:
    return text.rstrip().rstrip(_CLOSERS + "*†‡§").endswith((".", "!", "?", ":", ";", "…"))


def _right_edge(lines: list[Line], index: int, usual: float) -> float:
    """Where lines around this one end: beside a picture they are shorter than elsewhere."""
    near = [line.x1 for line in lines[max(0, index - 3):index + 3]]
    edge = max(near)
    slack = 2.5 * lines[index].size
    return edge if sum(1 for x in near if x >= edge - slack) >= 3 else max(edge, usual)


def _paragraphs(lines: list[Line], setting: Setting, usual_right: float) -> list[Para]:
    """Cut a run of lines down one column into paragraphs."""
    groups: list[list[Line]] = [[lines[0]]]
    ends: list[bool] = []
    for index in range(1, len(lines)):
        last, line = lines[index - 1], lines[index]
        following = lines[index + 1] if index + 1 < len(lines) else None
        right = _right_edge(lines, index - 1, usual_right)
        room = right - last.x1 - _first_word(line)
        if _begins(groups[-1], line, following, room, right, setting):
            ends.append(room <= 0.3 * line.size)
            groups.append([line])
        else:
            groups[-1].append(line)
    last = lines[-1]
    ends.append(_right_edge(lines, len(lines) - 1, usual_right) - last.x1 <= 3 * last.size)
    return [_para(group, full, setting) for group, full in zip(groups, ends)]


def _begins(group: list[Line], line: Line, following: Line | None, room: float, right: float,
            setting: Setting) -> bool:
    """Whether a line begins a new paragraph after the lines of a group."""
    last = group[-1]
    em = line.size
    step = line.y1 - last.y1
    pitch = setting.pitch(em)
    if last.mono and line.mono:
        return step > 3.2 * pitch
    if step < 0.8 * pitch and min(len(line.text), len(last.text)) <= 12:
        # A fraction, a root: a piece of this very line.
        return False
    text, before = line.text.lstrip(), last.text.rstrip()
    if abs(line.size - last.size) > 0.08 * max(line.size, last.size) or line.mono != last.mono:
        return line.mono != last.mono or not _runs_on(last, line, room)
    if before[-1:].isdigit() and re.match(r"\d+\.?\s+\D", text) and re.match(r"\d+\.?\s+\D", group[0].text):
        # Numbered entries that end with the number of a page.
        return True
    large = em >= 1.15 * setting.body
    if large and line.bold == last.bold and step < 1.6 * em and not re.match(r"\d+(\.\d+)*\s", text):
        return False
    if step > 1.25 * pitch + 0.5 or len(group) == 1 and _SECTION.fullmatch(before) and before.upper() == before:
        return True
    if _BULLET.match(line.text) or (_NUMBER.match(line.text) and (_ends_sentence(before)
                                                                  or room > 0 and not _INITIAL.match(line.text))):
        return True
    if _is_entry(before):
        return True
    short = room > 0.4 * em
    # A heading run into its paragraph may take more than one line.
    wraps = last.runs[-1][1] & line.runs[0][1] & BOLD and not _ends_sentence(before)
    if setting.emphatic(last) != setting.emphatic(line) and not wraps and (short or len(group) == 1 and last.bold):
        return True
    ended = _ends_sentence(before) or before[-1:].isdigit()
    opens = text.lstrip("\"'“‘«([")[:1]
    # What is said in brackets goes on with the sentence before it.
    aside = text[:1] in ("(", "[") and len(before) >= 40 and not _ends_sentence(before)
    if short and not aside and (ended or not opens.islower()):
        return True
    if room > 0.4 * (right - last.x0) and not aside:
        return True
    marked = _is_marked(group[0])
    if line.x0 > last.x0 + 0.7 * em and ended and not (marked and len(group) == 1):
        # The first line of a paragraph set in; the one after it goes back.
        return following is None or following.x0 < line.x0 - 0.7 * em or following.y0 <= line.y0
    if line.x0 < last.x0 - 0.7 * em:
        # Back at the margin: a new entry where entries hang from their first
        # line, or the text after a list.
        return len(group) > 1 or marked
    return False


def _is_entry(text: str) -> bool:
    """Whether a line is an entry of a list of contents, out to the number of its page."""
    return bool(_LEADERS.search(text) or re.search(r"\s…\s\d+$", text))


def _runs_on(last: Line, line: Line, room: float) -> bool:
    """Whether a sentence goes on from one line to the next though they differ
    in size: words in the middle of a paragraph may be set larger to stand out."""
    large = max(last.size, line.size)
    if room > 0.4 * line.size or large > 1.4 * min(last.size, line.size) or line.y1 - last.y1 > 1.7 * large \
            or _ends_sentence(last.text) or _is_entry(last.text.rstrip()):
        return False
    both = last.runs[-1][1] & line.runs[0][1] & BOLD
    if last.size > line.size and len(last.text) >= 40 and not last.bold and line.y1 - last.y1 < 1.4 * last.size \
            and line.text[:1].isalpha():
        # A word or two in small capitals at the end of a paragraph.
        return True
    return line.text.lstrip("\"'“‘«([ ")[:1].islower() or bool(both and not (last.bold and line.bold))


def _is_marked(line: Line) -> bool:
    return bool(_BULLET.match(line.text) or _NUMBER.match(line.text))


def _para(lines: list[Line], full: bool, setting: Setting) -> Para:
    sizes: Counter = Counter()
    for line in lines:
        sizes[line.size] += len(line.text)
    size = sizes.most_common(1)[0][0]
    if all(line.mono for line in lines) and (len(lines) > 1 or not _ADDRESS.search(lines[0].text)):
        return Para("pre", lines, size, full=False, runs=[[_listing(lines, setting), 0, ""]])
    para = Para("p", lines, size, full=full)
    runs: list[list] = []
    for line in lines:
        append_line(runs, line.runs, setting)
    para.runs = [[text, flags & ~setting.plain, href] for text, flags, href in runs]
    text = para.text
    leaders = _LEADERS.search(text)
    if leaders:
        for run in para.runs:
            run[0] = _LEADERS.sub(" … ", run[0])
        return para
    if _is_title(para, setting):
        para.kind = "h"
        return para
    match = _BULLET.match(text) or _NUMBER.match(text)
    if match and text[match.end():].strip():
        para.kind = "li"
        marker = match.group(1)
        para.marker = "•" if marker in _BULLETS + "*" else "–" if marker in "–—-" else marker
        _drop_start(para.runs, match.end())
    return para


def _drop_start(runs: list[list], count: int) -> None:
    while count and runs:
        taken = min(count, len(runs[0][0]))
        runs[0][0] = runs[0][0][taken:]
        count -= taken
        if not runs[0][0]:
            runs.pop(0)


def _is_mixed(para: Para, setting: Setting) -> bool:
    """Whether some of the words are bold and some are not, in the middle of a line."""
    if setting.plain & BOLD:
        return False
    bold = sum(len(run[0]) for run in para.runs if run[1] & BOLD)
    return bool(bold) and len(para.text) - bold > 12 and para.text.lstrip()[:1].isalpha()


def is_quoted(para: Para, setting: Setting) -> bool:
    """Whether a paragraph is one sentence or two in large italics: a quotation at the head of a chapter."""
    return (para.kind == "p" and para.size >= 1.1 * setting.body and len(para.text) <= 400
            and not setting.plain & ITALIC and all(run[1] & ITALIC for run in para.runs if run[0].strip()))


def _is_title(para: Para, setting: Setting) -> bool:
    text = para.text.strip()
    if len(text) > 160 or len(para.lines) > 4 or sum(1 for char in text if char.isalpha()) < 2:
        return False
    if len(text) > 50 and ends_like_prose(text.rstrip(_CLOSERS)) or len(text) > 30 and _is_mixed(para, setting):
        # A sentence set large to be noticed, or some of a paragraph.
        return False
    if para.size >= 1.15 * setting.body or _SECTION.fullmatch(text) and text.upper() == text:
        return True
    return (all(setting.emphatic(line) for line in para.lines) and para.size >= 0.92 * setting.body
            and len(text) <= 120 and not ends_like_prose(text) and not is_caption(text)
            and not _BULLET.match(text))


def _listing(lines: list[Line], setting: Setting) -> str:
    """Lines of a program as they stand, their indents counted in letters."""
    left = min(line.x0 for line in lines)
    widths = sorted((line.x1 - line.x0) / len(line.text) for line in lines if line.text.strip())
    letter = widths[len(widths) // 2] or 1.0
    pitch = setting.pitch(lines[0].size)
    out = []
    for index, line in enumerate(lines):
        if index and line.y1 - lines[index - 1].y1 > 1.6 * pitch:
            out.append("")
        out.append(" " * round((line.x0 - left) / letter) + line.text.strip())
    return "\n".join(out)


def append_line(runs: list[list], more: list[list], setting: Setting) -> None:
    """Add a line's runs after the runs of the lines before it, mending a word cut in two."""
    more = [list(run) for run in more]
    more[0][0] = more[0][0].lstrip()
    if not runs:
        runs.extend(more)
        return
    while len(runs) > 1 and not runs[-1][0].strip():
        runs.pop()
    before = runs[-1][0] = runs[-1][0].rstrip()
    following = "".join(run[0] for run in more)
    if len(before) > 1 and before[-1] in _HYPHENS and before[-2].isalpha() and following[:1].isalpha():
        if before[-1] == "\xad" or following[0].islower() and not _keeps_hyphen(before, following, setting):
            runs[-1][0] = before[:-1]
    elif before and runs[-1][2]:
        # The blank between two lines is no part of a link.
        runs.append([" ", runs[-1][1], ""])
    elif before:
        runs[-1][0] = before + " "
    runs.extend(more)


def _keeps_hyphen(before: str, following: str, setting: Setting) -> bool:
    """Whether a hyphen at the end of a line belongs to the word: "well-known"."""
    head = re.search(r"[^\W\d_]+(?:[-‐][^\W\d_]+)*$", before[:-1])
    tail = re.match(r"[^\W\d_]+", following)
    if not head or not tail:
        return True
    start, end = head.group().casefold(), tail.group().casefold()
    words = setting.words
    if words[start + "-" + end] or words[start + end]:
        return words[start + "-" + end] > words[start + end]
    # Seen nowhere else: a compound when it has a hyphen already, or when both
    # halves are words the document uses by themselves.
    if "-" in start:
        return True
    least = 1 if min(len(start), len(end)) >= 5 else 2
    return min(len(start), len(end)) >= 3 and words[start] >= least and words[end] >= least


# ---------------------------------------------------------------- a page


def paragraphs_of(lines: list[Line], setting: Setting, pictures: list[Box]) -> list[Para | int]:
    """A page's text as paragraphs in reading order, with its pictures between
    them: a picture is given as its position in `pictures`."""
    lines = _without_leaders(lines)
    listed = _contents_page(lines, setting) if not pictures else None
    if listed is not None:
        return list(listed)
    chunks = _chunks([line for item in _tables(_in_order(lines))
                      for line in (item.lines if isinstance(item, Table) else [item])])
    lefts: Counter = Counter(round(line.x0 / 4) for line in lines)
    rights: dict[int, float] = {}
    for line in lines:
        key = round(line.x0 / 4)
        rights[key] = max(rights.get(key, 0.0), line.x1)
    groups: list[list[Para]] = []
    for chunk in chunks:
        # The edge of the column is where the lines that start where these do end.
        key = Counter(round(line.x0 / 4) for line in chunk).most_common(1)[0][0]
        groups.append(_paragraphs(chunk, setting, rights.get(key, 0.0)))
    _place(groups, lines)

    # A picture beside running text goes after the paragraph it starts next
    # to; any other takes its own place in the order, with its caption.
    inside: dict[int, list[tuple[int, int]]] = {}
    apart: list[int] = []
    boxes = [around(para.box for para in group) for group in groups]
    for number, picture in enumerate(pictures):
        host = next((n for n, box in enumerate(boxes) if box[1] < picture[1] - 4 and picture[1] < box[3] - 12
                     and len(groups[n]) > 0 and sum(len(para.lines) for para in groups[n]) >= 4), None)
        if host is None:
            apart.append(number)
            continue
        after = next((n for n, para in enumerate(groups[host]) if para.box[3] >= picture[1]), 0)
        inside.setdefault(host, []).append((after, number))
    captions: dict[int, list[Para]] = {}
    for n, group in enumerate(groups):
        number = _captioned(group, boxes[n], pictures, setting)
        if number is not None:
            captions.setdefault(number, []).extend(group)
            groups[n] = []
    kept = [n for n, group in enumerate(groups) if group]
    # A picture has no place in the file's order: it is taken to come after
    # whatever is above it.
    entries: list[tuple[float, Box, int, int]] = [(float(n), boxes[n], 0, n) for n in kept]
    for number in apart:
        above = [n for n in kept if boxes[n][3] <= pictures[number][1] + 6
                 and _shared(boxes[n][0], boxes[n][2], pictures[number][0], pictures[number][2]) > 0]
        entries.append((max(above, default=-1) + 0.5, pictures[number], 1, number))
    entries.sort(key=lambda entry: entry[0])
    out: list[Para | int] = []

    def picture(number: int) -> None:
        above = [para for para in captions.get(number, []) if para.box[1] < pictures[number][1]]
        out.extend(above)
        out.append(number)
        out.extend(para for para in captions.get(number, []) if not any(para is other for other in above))

    for position in _reading_order([entry[1] for entry in entries]):
        _, _, is_picture, n = entries[position]
        if is_picture:
            picture(n)
            continue
        hosted = inside.get(n, [])
        for index, para in enumerate(groups[n]):
            out.append(para)
            for after, number in hosted:
                if after == index:
                    picture(number)
    return _one_listing(out, setting)


def _one_listing(items: list[Para | int], setting: Setting) -> list[Para | int]:
    """Put together a program whose lines were parted by how far they are set in."""
    out: list[Para | int] = []
    for item in items:
        last = out[-1] if out else None
        if isinstance(item, Para) and isinstance(last, Para) and item.kind == last.kind == "pre":
            step = item.lines[0].y1 - last.lines[-1].y1
            if 0 < step <= 3.2 * setting.pitch(item.size):
                last.lines = last.lines + item.lines
                last.runs = [[_listing(last.lines, setting), 0, ""]]
                continue
        out.append(item)
    return out


def _captioned(group: list[Para], box: Box, pictures: list[Box], setting: Setting) -> int | None:
    """The picture a short group of small print belongs to, or None."""
    words = sum(len(para.text) for para in group)
    small = all(para.size < 0.95 * setting.body for para in group)
    if words > 600 or not (small or is_caption(group[0].text)):
        return None
    best = None
    for number, picture in enumerate(pictures):
        across = _shared(box[0], box[2], picture[0], picture[2])
        down = _shared(box[1], box[3], picture[1], picture[3])
        near = (across > 0 and -26 <= down <= 6) or (down > 0 and -20 <= across <= 6)
        if near and (best is None or abs(down) < best[0]):
            best = (abs(down), number)
    return best[1] if best else None


def _place(groups: list[list[Para]], lines: list[Line]) -> None:
    """Say which paragraphs are centred and which are set in from the margin."""
    body = [line for line in lines if len(line.text) > 40]
    if not body:
        return
    left = min(line.x0 for line in body)
    right = max(line.x1 for line in body)
    for group in groups:
        own = around(para.box for para in group)
        for para in group:
            if para.kind not in ("p", "h") or not para.lines:
                continue
            em = para.size
            if own[2] - own[0] < 0.5 * (right - left) and len(para.lines) > 2:
                continue
            if sum(1 for each in group for line in each.lines if abs(line.x0 - para.box[0]) < 2
                   and abs(line.x1 - para.box[2]) > 2 * em) >= 2:
                # All start at one edge, which is in the middle of the page by chance.
                continue
            middle = (left + right) / 2
            if all(abs((line.x0 + line.x1) / 2 - middle) < 0.6 * em and line.x0 > left + 1.5 * em
                   and line.x1 < right - 1.5 * em for line in para.lines):
                para.centred = True
            elif para.kind == "p" and len(para.lines) > 1 and len(group) > 1:
                margin = Counter(round(line.x0) for each in group for line in each.lines).most_common(1)[0][0]
                step = min(line.x0 for line in para.lines) - margin
                if 1.2 * em < step < 8 * em:
                    para.indent = 1


def is_scrap(para: Para, body: float) -> bool:
    """Whether a paragraph is a piece of a formula that stood within a line."""
    text = para.text.strip()
    if para.kind != "p" or not para.lines or len(text) > 24 or para.size > 0.85 * body:
        return False
    return len(text) <= 2 or any(line.math > 0 or _SIGNS.search(line.text) for line in para.lines)


def alike(para: Para, following: Para) -> bool:
    """Whether two paragraphs are of one size where they would meet: some words
    of either may be set larger."""
    return any(abs(last.size - first.size) <= 0.04 * last.size
               for last in para.lines[-3:] for first in following.lines)


def goes_on(para: Para, following: Para, apart: bool = True) -> bool:
    """Whether a paragraph is carried on by one in the next column or on the
    next page, or, when they are not that far `apart`, lower down its own."""
    if para.kind not in ("p", "li") or following.kind != "p" or following.centred or para.centred:
        return False
    if not alike(para, following):
        return False
    if para.aside != following.aside or para.lines[-1].face != following.lines[0].face:
        return False
    runs = list(para.runs)
    while len(runs) > 1 and (runs[-1][1] & SUPER or not runs[-1][0].strip()):
        # The number of a note, after the full stop.
        runs.pop()
    before, after = "".join(run[0] for run in runs).rstrip(), following.text.lstrip()
    if not before or not after or _LEADERS.search(before) or "…" in before[-8:] or is_caption(after):
        return False
    first = after.lstrip("\"'“‘([")[:1]
    if before[-1] in _HYPHENS and first.islower():
        return True
    if _ends_sentence(before):
        return False
    if first.islower():
        return True
    # A name, a number: only what fills its line and has more to say.
    return apart and para.full and len(before) > 40 and (len(following.lines) > 1 or len(after) > 60)
