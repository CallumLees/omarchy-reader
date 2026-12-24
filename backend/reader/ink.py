"""What is on a page besides its words: found by looking at the page itself.

A PDF names its photographs but not its drawings; a diagram is a thousand
separate strokes. So the page is drawn small, the text is wiped off it, and
whatever ink is left in one place is a picture, a table's lines, or a frame.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

Box = tuple[float, float, float, float]

# How unlike the paper a pixel has to be. A pale tint behind text is paper.
_CONTRAST = 26
# Marks closer than about two cells belong together. In pixels.
_CELL = 3
_MAX_MARKS = 400
# How far from the paper towards black (or, on a dark page, white) print is:
# nearly all of it is past the first, and its middle past the second.
_DIM = 0.33
_DARK = 0.57
# The most of a page, in points, that is left without a place to cut it if it is type.
_UNCUT = 48


@dataclass(slots=True)
class Mark:
    """A patch of connected ink. The box is in points."""

    box: Box
    cells: set[tuple[int, int]]

    @property
    def width(self) -> float:
        return self.box[2] - self.box[0]

    @property
    def height(self) -> float:
        return self.box[3] - self.box[1]


class Ink:
    """One page drawn small, as ink or no ink."""

    def __init__(self, width: int, height: int, grey: bytes, dpi: int) -> None:
        self.width = width
        self.height = height
        self.scale = dpi / 72
        self.grey = grey
        paper = 255
        if grey.count(255) * 2 < len(grey):
            paper = Counter(grey).most_common(1)[0][0] if grey else 255
        self.paper = paper
        reach = max(paper, 255 - paper)
        self.dim, self.dark = (bytes(1 if abs(value - paper) > share * reach else 0 for value in range(256))
                               for share in (_DIM, _DARK))
        self.bits = bytearray(grey.translate(
            bytes(1 if abs(value - paper) > _CONTRAST else 0 for value in range(256))))

    def _pixels(self, box: Box, pad: int = 0) -> tuple[int, int, int, int]:
        x0, y0, x1, y1 = box
        return (max(0, int(x0 * self.scale) - pad), max(0, int(y0 * self.scale) - pad),
                min(self.width, int(x1 * self.scale) + 1 + pad),
                min(self.height, int(y1 * self.scale) + 1 + pad))

    def erase(self, boxes: Iterable[Box]) -> None:
        """Wipe text off the page."""
        for box in boxes:
            x0, y0, x1, y1 = self._pixels(box, 1)
            if x1 <= x0:
                continue
            blank = bytes(x1 - x0)
            for y in range(y0, y1):
                self.bits[y * self.width + x0:y * self.width + x1] = blank

    def rules(self, length: float) -> list[Box]:
        """The level lines on the page at least so long, in points, from the top down.

        To be asked before the text is wiped off, which takes with it any rule
        close to a line of type.
        """
        least = int(length * self.scale)
        run = b"\1" * least
        found: list[list[int]] = []
        for y in range(self.height):
            start = y * self.width
            end = start + self.width
            at = self.bits.find(run, start, end)
            while at >= 0:
                stop = self.bits.find(0, at, end)
                stop = stop if stop >= 0 else end
                shades = self.grey[at:stop]
                # A line is of one shade, but for what stands on it; words never are.
                usual = Counter(shades).most_common(1)[0][0]
                if sum(1 for shade in shades if abs(shade - usual) <= 12) >= 0.8 * len(shades):
                    x0, x1 = at - start, stop - start
                    above = next((box for box in reversed(found) if box[3] == y
                                  and abs(box[0] - x0) < 4 and abs(box[2] - x1) < 4), None)
                    if above is None:
                        found.append([x0, y, x1, y + 1])
                    else:
                        above[3] = y + 1
                at = self.bits.find(run, stop, end)
        return [(x0 / self.scale, y0 / self.scale, x1 / self.scale, y1 / self.scale)
                for x0, y0, x1, y1 in found if (y1 - y0) / self.scale < 5]

    def amount(self, box: Box) -> int:
        """How many pixels of ink are inside a box."""
        x0, y0, x1, y1 = self._pixels(box)
        return sum(self.bits.count(1, y * self.width + x0, y * self.width + x1)
                   for y in range(y0, y1)) if x1 > x0 else 0

    def flat(self, box: Box) -> bool:
        """Whether a box is filled with ink of one shade: a coloured panel, not a picture."""
        x0, y0, x1, y1 = self._pixels(box)
        if self.amount(box) < 0.35 * (x1 - x0) * (y1 - y0):
            return False
        shades: Counter = Counter()
        for y in range(y0, y1):
            row = slice(y * self.width + x0, y * self.width + x1)
            shades.update(grey for grey, bit in zip(self.grey[row], self.bits[row]) if bit)
        total = sum(shades.values())
        return bool(total) and shades.most_common(1)[0][1] >= 0.85 * total

    def bounds(self, box: Box | None = None) -> Box | None:
        """The smallest box, in points, around the ink; stray specks do not count."""
        x0, y0, x1, y1 = self._pixels(box) if box else (0, 0, self.width, self.height)
        if x1 <= x0 or y1 <= y0:
            return None
        rows = [self.bits.count(1, y * self.width + x0, y * self.width + x1) for y in range(y0, y1)]
        top, bottom = _extent(rows)
        if top is None:
            return None
        # A column's ink, counted by taking every width-th pixel.
        window = bytes(self.bits[(y0 + top) * self.width:(y0 + bottom + 1) * self.width])
        columns = [window[x::self.width].count(1) for x in range(x0, x1)]
        left, right = _extent(columns)
        if left is None:
            return None
        return ((x0 + left) / self.scale, (y0 + top) / self.scale,
                (x0 + right + 1) / self.scale, (y0 + bottom + 1) / self.scale)

    def cuts(self, box: Box, spacing: float = 6.0) -> list[float]:
        """Heights, in points, at which the part of the page in a box can be cut
        in two without cutting through a line of type."""
        x0, y0, x1, y1 = self._pixels(box)
        if x1 <= x0 or y1 <= y0:
            return []
        rows = [self.grey[y * self.width + x0:y * self.width + x1] for y in range(y0, y1)]
        # Type is many strokes side by side. The upright lines of a table are
        # few, and the shadow down a scan's edge is none, however dark.
        strokes = [row.translate(self.dim).count(b"\0\1") for row in rows]
        solid = [row.translate(self.dark).count(1) for row in rows]
        inked = sorted(count for count in strokes if count)
        level = min(strokes) + max(1, inked[3 * len(inked) // 4] // 16 if inked else 0)
        most = min(solid) + max(1, (x1 - x0) // 25)
        found: list[float] = []
        start = None
        for index, clear in enumerate([a <= level and b <= most for a, b in zip(strokes, solid)] + [False]):
            if clear:
                start = index if start is None else start
            elif start is not None:
                middle = (y0 + (start + index) / 2) / self.scale
                if start and (not found or middle - found[-1] >= spacing):
                    found.append(middle)
                start = None
        edges = [y0 / self.scale] + found + [y1 / self.scale]
        for above, below in zip(edges, edges[1:]):
            if below - above > _UNCUT:
                top = int(above * self.scale) - y0
                found.extend((y0 + top + row) / self.scale
                             for row in _between_lines(strokes[top:int(below * self.scale) - y0], self.scale))
        return sorted(found)

    def halves(self, box: Box) -> tuple[Box, Box] | None:
        """The two pages of an open book laid on a scanner, without the shadow
        between them; None when nothing parts a page down its middle."""
        x0, y0, x1, y1 = self._pixels(box)
        across, down = x1 - x0, y1 - y0
        if across < 80 or down < 80:
            return None
        turns = self._turns(x0, y0, x1, y1)
        level = _quiet(turns)
        window = self.grey[y0 * self.width:y1 * self.width]
        shade = [sum(window[x::self.width]) / down for x in range(x0, x1)]
        middle = range(int(0.42 * across), int(0.58 * across))
        light = max(shade[x] for x in middle)
        fold = min(middle, key=shade.__getitem__)
        if light - shade[fold] >= 12:
            # From the darkest of the shadow out past its ragged edge, to
            # where it is half gone. In the middle of a page of type no
            # column is clear of print.
            half = (light + shade[fold]) / 2
            reach = int(0.07 * across)
            edges = []
            for side in (range(fold, fold - reach, -1), range(fold, fold + reach)):
                clear = [x for x in side if turns[x] <= level and x != fold]
                if not clear:
                    return None
                edges.append(next((x for x in clear if shade[x] > half), max(clear, key=shade.__getitem__)))
            left, right = edges
        else:
            blank = [x for x in middle if turns[x] <= level]
            longest: list[int] = []
            run: list[int] = []
            for x in blank:
                run = run + [x] if run and x == run[-1] + 1 else [x]
                longest = max(longest, run, key=len)
            if len(longest) < 0.02 * across:
                return None
            left = right = longest[len(longest) // 2]
        return ((x0 / self.scale, box[1], (x0 + left) / self.scale, box[3]),
                ((x0 + right) / self.scale, box[1], x1 / self.scale, box[3]))

    def print(self, box: Box) -> int:
        """How much dark print there is in a box, away from its sides. The
        shading of blank paper comes to nothing, however uneven."""
        x0, y0, x1, y1 = self._pixels(box)
        margin = (x1 - x0) // 20
        return sum(self._turns(x0 + margin, y0, x1 - margin, y1, both=False))

    def _turns(self, x0: int, y0: int, x1: int, y1: int, both: bool = True) -> list[int]:
        """How often each column goes from light to dark: often through lines
        of type, hardly ever down a shadow, however dark."""
        counts = [0] * (x1 - x0)
        for shades in (self.dark, self.dim) if both else (self.dark,):
            window = self.grey[y0 * self.width:y1 * self.width].translate(shades)
            for x in range(x0, x1):
                counts[x - x0] += window[x::self.width].count(b"\0\1")
        return counts

    def marks(self) -> list[Mark]:
        """The patches of ink on the page, largest first."""
        cells: dict[tuple[int, int], list[int]] = {}
        width = self.width
        bits = self.bits
        for y in range(self.height):
            start = y * width
            end = start + width
            at = bits.find(1, start, end)
            row = y // _CELL
            while at >= 0:
                x = at - start
                column = x // _CELL
                edge = min(end, start + (column + 1) * _CELL)
                stop = bits.find(0, at, edge)
                last = (stop if stop >= 0 else edge) - start - 1
                known = cells.get((column, row))
                if known is None:
                    cells[(column, row)] = [x, y, last, y]
                else:
                    known[0] = min(known[0], x)
                    known[2] = max(known[2], last)
                    known[3] = y
                at = bits.find(1, edge, end)
        marks = []
        unseen = set(cells)
        while unseen:
            first = unseen.pop()
            patch = {first}
            edge_cells = [first]
            while edge_cells:
                column, row = edge_cells.pop()
                for near in ((column - 1, row - 1), (column, row - 1), (column + 1, row - 1),
                             (column - 1, row), (column + 1, row),
                             (column - 1, row + 1), (column, row + 1), (column + 1, row + 1)):
                    if near in unseen:
                        unseen.discard(near)
                        patch.add(near)
                        edge_cells.append(near)
            boxes = [cells[cell] for cell in patch]
            marks.append(Mark((min(box[0] for box in boxes) / self.scale,
                               min(box[1] for box in boxes) / self.scale,
                               (max(box[2] for box in boxes) + 1) / self.scale,
                               (max(box[3] for box in boxes) + 1) / self.scale), patch))
        marks.sort(key=lambda mark: -len(mark.cells))
        return marks[:_MAX_MARKS]

    def cells_inside(self, mark: Mark, box: Box) -> int:
        """How much of a mark lies well inside a box."""
        x0, y0, x1, y1 = (value * self.scale / _CELL for value in box)
        return sum(1 for column, row in mark.cells
                   if x0 + 1 <= column <= x1 - 2 and y0 + 1 <= row <= y1 - 2)

    def strokes(self, mark: Mark) -> tuple[int, int]:
        """How many separate lines run across most of a mark, and how many down it."""
        across: Counter = Counter()
        down: Counter = Counter()
        for column, row in mark.cells:
            across[row] += 1
            down[column] += 1
        columns = max(1, len(down))
        rows = max(1, len(across))
        return (_groups(row for row, count in across.items() if count >= 0.7 * columns),
                _groups(column for column, count in down.items() if count >= 0.7 * rows))


def _between_lines(strokes: list[int], scale: float) -> list[int]:
    """Where lines of type that slope, so that no row is clear of them all, are
    parted best. None are given unless the rows come and go as lines do."""
    near, far = int(5 * scale), int(12 * scale)
    rows: list[int] = []
    for row in range(near, len(strokes) - near):
        count = strokes[row]
        most = max(strokes[max(0, row - far):row + far + 1])
        if most and count <= 0.5 * most and count == min(strokes[row - near:row + near + 1]) \
                and (not rows or row - rows[-1] > near):
            rows.append(row)
    steps = sorted(b - a for a, b in zip(rows, rows[1:]))
    if len(steps) < 3:
        return []
    usual = steps[len(steps) // 2]
    steady = sum(1 for step in steps if abs(step - usual) <= 0.25 * usual)
    return rows if usual <= 24 * scale and steady >= 0.6 * len(steps) else []


def _quiet(turns: list[int]) -> int:
    """The most a column between two columns of type goes from light to dark."""
    inked = sorted(count for count in turns if count > 4)
    return max(4, int(0.12 * inked[len(inked) // 2])) if inked else 4


def _groups(numbers: Iterable[int]) -> int:
    ordered = sorted(numbers)
    return sum(1 for index, number in enumerate(ordered)
               if not index or number > ordered[index - 1] + 1)


def _extent(counts: list[int]) -> tuple[int, int] | tuple[None, None]:
    """The first and last place with ink, passing over specks with nothing near them."""
    inked = [index for index, count in enumerate(counts) if count]
    if not inked:
        return None, None

    def solid(index: int) -> bool:
        return sum(counts[max(0, index - 3):index + 4]) >= 4

    kept = [index for index in inked if solid(index)] or inked
    return kept[0], kept[-1]
