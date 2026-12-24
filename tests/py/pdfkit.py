"""Writes small PDF files for the tests, with nothing but the standard library."""

import hashlib
import os
import zlib

FONTS = {"body": "Times-Roman", "bold": "Times-Bold", "italic": "Times-Italic", "sans": "Helvetica-Bold",
         "mono": "Courier"}
WIDTH, HEIGHT = 612, 792
_PAD = bytes.fromhex("28BF4E5E4E758A4164004E56FFFA01082E2E00B6D0683E802F0CA9FE6453697A")
# Printing is allowed, copying is not.
NO_COPYING = -20 & ~0x10 | -4096


class Page:
    """One page; places are given in points from its top left."""

    def __init__(self, width=WIDTH, height=HEIGHT):
        self.width, self.height = width, height
        self.parts = []
        self.links = []
        self.image = None

    def text(self, x, y, words, font="body", size=11):
        words = words.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
        self.parts.append("BT /%s %g Tf 1 0 0 1 %g %g Tm (%s) Tj ET" % (font, size, x, self.height - y, words))
        return self

    def lines(self, x, y, lines, font="body", size=11, step=14):
        for number, words in enumerate(lines):
            self.text(x, y + number * step, words, font, size)
        return self

    def upwards(self, x, y, words, size=11):
        """Words set sideways, reading up the page from y."""
        self.parts.append("BT /body %g Tf 0 1 -1 0 %g %g Tm (%s) Tj ET" % (size, x, self.height - y, words))
        return self

    def box(self, x, y, width, height, grey=0.2):
        self.parts.append("%g g %g %g %g %g re f 0 g" % (grey, x, self.height - y - height, width, height))
        return self

    def frame(self, x, y, width, height):
        self.parts.append("0.8 w %g %g %g %g re S" % (x, self.height - y - height, width, height))
        return self

    def link(self, x, y, width, target):
        """A link over the words whose baseline is at y: an address, or a page counted from 1."""
        self.links.append(((x, self.height - y - 3, x + width, self.height - y + 10), target))
        return self

    def scan(self, columns, rows, grey):
        """Fill the page with a picture, given as one byte of grey a pixel."""
        self.image = (columns, rows, grey)
        return self


def _rc4(key, data):
    state = list(range(256))
    j = 0
    for i in range(256):
        j = (j + state[i] + key[i % len(key)]) & 255
        state[i], state[j] = state[j], state[i]
    out = bytearray()
    i = j = 0
    for byte in data:
        i = (i + 1) & 255
        j = (j + state[i]) & 255
        state[i], state[j] = state[j], state[i]
        out.append(byte ^ state[(state[i] + state[j]) & 255])
    return bytes(out)


def _string(text):
    return "<%s>" % (b"\xfe\xff" + text.encode("utf-16-be")).hex()


def make(directory, name="book.pdf", pages=(), title="", author="", outline=(), password=None, copying=True):
    """Write a PDF and return its path.

    `outline` is (title, page counted from 1, children) with the children
    optional. A `password` must be given to open the file; without `copying`
    it opens freely but asks that its text not be taken out.
    """
    objects = []

    def add(body):
        objects.append(body if isinstance(body, bytes) else body.encode("latin-1"))
        return len(objects)

    def stream(data, extra=""):
        data = zlib.compress(data)
        return b"<< /Length %d /Filter /FlateDecode %s >>\nstream\n" % (len(data), extra.encode()) \
            + data + b"\nendstream"

    catalog, tree = add(""), add("")
    fonts = " ".join("/%s %d 0 R" % (name_, add(
        "<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding >>" % base))
        for name_, base in FONTS.items())
    numbers = [add("") for _ in pages]
    for number, page in zip(numbers, pages):
        content = "\n".join(page.parts)
        extra = ""
        if page.image:
            columns, rows, grey = page.image
            image = add(stream(bytes(grey), "/Type /XObject /Subtype /Image /Width %d /Height %d "
                               "/ColorSpace /DeviceGray /BitsPerComponent 8" % (columns, rows)))
            content = "q %g 0 0 %g 0 0 cm /Scan Do Q\n" % (page.width, page.height) + content
            extra = "/XObject << /Scan %d 0 R >>" % image
        body = add(stream(content.encode("cp1252")))
        notes = []
        for box, target in page.links:
            action = "/A << /S /URI /URI (%s) >>" % target if isinstance(target, str) \
                else "/Dest [%d 0 R /Fit]" % numbers[target - 1]
            notes.append("%d 0 R" % add("<< /Type /Annot /Subtype /Link /Rect [%g %g %g %g] /Border [0 0 0] %s >>"
                                        % (*box, action)))
        objects[number - 1] = (
            "<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %g %g] /Contents %d 0 R /Annots [%s] "
            "/Resources << /Font << %s >> %s >> >>"
            % (tree, page.width, page.height, body, " ".join(notes), fonts, extra)).encode()
    objects[tree - 1] = ("<< /Type /Pages /Count %d /Kids [%s] >>"
                         % (len(numbers), " ".join("%d 0 R" % number for number in numbers))).encode()

    def branch(entries, parent):
        own = [add("") for _ in entries]
        for position, (number, entry) in enumerate(zip(own, entries)):
            words, page, children = (tuple(entry) + ((),))[:3]
            parts = ["/Title %s /Parent %d 0 R /Dest [%d 0 R /Fit]" % (_string(words), parent, numbers[page - 1])]
            if position:
                parts.append("/Prev %d 0 R" % own[position - 1])
            if position + 1 < len(own):
                parts.append("/Next %d 0 R" % own[position + 1])
            if children:
                first, last = branch(children, number)
                parts.append("/First %d 0 R /Last %d 0 R /Count %d" % (first, last, len(children)))
            objects[number - 1] = ("<< %s >>" % " ".join(parts)).encode()
        return own[0], own[-1]

    root = "/Type /Catalog /Pages %d 0 R" % tree
    if outline:
        top = add("")
        first, last = branch(outline, top)
        objects[top - 1] = ("<< /Type /Outlines /First %d 0 R /Last %d 0 R /Count %d >>"
                            % (first, last, len(outline))).encode()
        root += " /Outlines %d 0 R" % top
    objects[catalog - 1] = ("<< %s >>" % root).encode()

    trailer = "/Root %d 0 R" % catalog
    secret = password is not None or not copying
    if not secret and (title or author):
        # In a protected file these would have to be enciphered too.
        trailer += " /Info %d 0 R" % add("<< /Title %s /Author %s >>" % (_string(title), _string(author)))
    key = None
    if secret:
        identity = hashlib.md5(name.encode()).digest()
        allowed = NO_COPYING if not copying else -4
        user = ((password or "").encode() + _PAD)[:32]
        owner = _rc4(hashlib.md5((b"owner" + _PAD)[:32]).digest()[:5], user)
        key = hashlib.md5(user + owner + (allowed & 0xFFFFFFFF).to_bytes(4, "little") + identity).digest()[:5]
        guard = add("<< /Filter /Standard /V 1 /R 2 /Length 40 /P %d /O <%s> /U <%s> >>"
                    % (allowed, owner.hex(), _rc4(key, _PAD).hex()))
        trailer += " /Encrypt %d 0 R /ID [<%s> <%s>]" % (guard, identity.hex(), identity.hex())

    out = bytearray(b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n")
    places = []
    for number, body in enumerate(objects, 1):
        if key is not None and b"stream\n" in body:
            head, _, rest = body.partition(b"stream\n")
            data = rest[:-len(b"\nendstream")]
            own = hashlib.md5(key + number.to_bytes(3, "little") + b"\0\0").digest()[:10]
            body = head + b"stream\n" + _rc4(own, data) + b"\nendstream"
        places.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % place for place in places)
    out += ("trailer\n<< /Size %d %s >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, trailer, start)).encode()
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, name)
    with open(path, "wb") as handle:
        handle.write(out)
    return path


def spread(columns=820, rows=600, left=20, right=20, slope=0.0):
    """Two pages of an open book on a scanner, with the shadow between them:
    `left` and `right` are how many lines of print each has."""
    grey = bytearray(b"\xf8" * (columns * rows))
    middle = columns // 2
    for side, lines in ((0, left), (1, right)):
        start = 60 if side == 0 else middle + 50
        for line in range(lines):
            for x in range(start, start + 290):
                if (x - start) % 9 < 6:
                    top = int(60 + line * 22 + slope * (x - start))
                    for y in range(top, top + 9):
                        grey[y * columns + x] = 30
    for y in range(rows):
        for x in range(middle - 14, middle + 14):
            grey[y * columns + x] = min(grey[y * columns + x], 60 + 12 * abs(x - middle))
    return grey


def printed(columns=612, rows=792, lines=30, top=60, step=22, thick=9):
    """A page as a scanner sees it: rows of dark strokes on white."""
    grey = bytearray(b"\xff" * (columns * rows))
    for line in range(lines):
        for y in range(top + line * step, top + line * step + thick):
            for x in range(60, columns - 60):
                if x % 9 < 6:
                    grey[y * columns + x] = 30
    return grey
