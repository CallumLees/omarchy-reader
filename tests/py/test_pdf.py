"""PDF files: text set again, pictures cut out, pages shown as they are."""

import os
import re
import shutil
import tempfile
import unittest
from unittest import mock

import support  # noqa: F401  (puts the backend on the path)
import pdfkit
from pdfkit import Page

from reader import images, layout, library, pdf, poppler
from reader.errors import ReaderError

PROSE = (
    "The road went on, as roads do, past the mill and the three poplars,",
    "and nobody who walked it that morning thought to ask where it meant",
    "to end. There were larks over the barley and a smell of rain that had",
    "not yet come, and the dust lay white and soft along the verges there.",
)
WORDS = " ".join(PROSE)


def book_pages(count=8, body=PROSE):
    """Pages with a running head and a number, a chapter on every second one."""
    pages = []
    for number in range(1, count + 1):
        page = Page().text(72, 40, "The Long Walk", "italic", 9).text(300, 760, str(number), size=9)
        y = 100
        if number % 2:
            page.text(72, y, "Chapter %d" % (number // 2 + 1), "sans", 20)
            y += 40
        for paragraph in range(4):
            page.lines(72, y, ["%d.%d %s" % (number, paragraph + 1, body[0][:58])] + list(body[1:3]) + ["and soft."])
            y += 80
        pages.append(page)
    return pages


@unittest.skipUnless(poppler.available(), "poppler is not installed")
class PdfCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="reader-test-")
        self.addCleanup(shutil.rmtree, self.root)
        self.out = os.path.join(self.root, "out")

    def make(self, *pages, **options):
        return pdfkit.make(self.root, pages=pages, **options)

    def convert(self, *pages, **options):
        return pdf.convert(self.make(*pages, **options), self.out)

    def texts(self, book, kind="p"):
        return [block["t"] for block in book.blocks if block["k"] == kind]


class TextTest(PdfCase):
    def test_lines_become_paragraphs(self):
        page = Page().lines(72, 100, PROSE).lines(72, 176, PROSE[:2])
        book = self.convert(page)
        self.assertEqual(self.texts(book), [WORDS, " ".join(PROSE[:2])])

    def test_paragraphs_marked_by_an_indent(self):
        page = Page().lines(72, 100, PROSE).text(72, 156, "at noon.").text(90, 170, PROSE[0][:60]) \
            .lines(72, 184, PROSE[1:])
        self.assertEqual(len(self.texts(self.convert(page))), 2)

    def test_a_word_cut_in_two_is_mended(self):
        lines = ["The morning was bright and there was a great deal of walk-",
                 "ing to be done before the well-known inn, a low and white-",
                 "washed house. A white house is washed; the well-known one was",
                 "white, and washed with rain. It was well-known, as was said."]
        text = self.texts(self.convert(Page().lines(72, 100, lines)))[0]
        self.assertIn("great deal of walking to be done", text)
        self.assertIn("low and white-washed house", text)
        self.assertIn("the well-known inn", text)

    def test_a_paragraph_goes_on_over_the_page(self):
        first = Page().lines(72, 700, PROSE[:3])
        second = Page().lines(72, 80, ["not yet come, and the dust lay white."])
        self.assertEqual(self.texts(self.convert(first, second)),
                         [" ".join(PROSE[:3]) + " not yet come, and the dust lay white."])

    def test_the_furniture_of_the_page_is_left_out(self):
        book = self.convert(*book_pages())
        said = " ".join(block.get("t", "") for block in book.blocks)
        self.assertNotIn("The Long Walk", said)
        self.assertNotIn("8", [block.get("t") for block in book.blocks])
        self.assertEqual(self.texts(book, "h"), ["Chapter 1", "Chapter 2", "Chapter 3", "Chapter 4"])

    def test_emphasis_is_kept(self):
        page = Page().lines(72, 100, PROSE).text(72, 156, "It was").text(104, 156, "very", "italic")
        text = self.texts(self.convert(page))[0]
        self.assertIn("<i>very</i>", text)

    def test_two_columns_are_read_one_after_the_other(self):
        left = ["left %d the road went on past the mill" % n for n in range(1, 21)]
        right = ["right %d and nobody thought to ask it" % n for n in range(1, 21)]
        page = Page()
        for n in range(20):
            page.text(60, 100 + 14 * n, left[n], size=10).text(320, 100 + 14 * n, right[n], size=10)
        said = " ".join(self.texts(self.convert(page)))
        self.assertLess(said.index("left 20"), said.index("right 1 "))

    def test_lists_and_listings(self):
        page = Page().lines(72, 100, PROSE) \
            .text(90, 170, "• the first of the things to take") \
            .text(90, 184, "• the second of the things to take") \
            .lines(72, 220, ["for step in road:", "    walk(step)", "    rest()"], "mono", 10, 12) \
            .text(72, 256, "}", "mono", 10)
        book = self.convert(page)
        self.assertEqual([(block["m"], block["t"]) for block in book.blocks if block["k"] == "li"],
                         [("•", "the first of the things to take"), ("•", "the second of the things to take")])
        self.assertEqual(self.texts(book, "pre"), ["for step in road:\n    walk(step)\n    rest()\n}"])

    def test_a_table_is_shown_as_printed_after_the_words_before_it(self):
        page = Page().lines(72, 100, PROSE)
        rows = [("Tree", "Height", "Girth"), ("Poplar", "31 m", "2.4 m"), ("Willow", "18 m", "3.0 m"),
                ("Alder", "20 m", "1.1 m"), ("Elm", "29 m", "3.6 m")]
        for number, row in enumerate(rows):
            for column, words in enumerate(row):
                page.text(90 + 130 * column, 190 + 16 * number, words, "body" if number else "bold")
        page.lines(72, 300, PROSE)
        book = self.convert(page)
        self.assertEqual([block["k"] for block in book.blocks], ["p", "img", "p"])
        self.assertNotIn("Poplar", " ".join(self.texts(book)))
        self.assertTrue(book.blocks[1]["cut"])

    def test_a_heading_run_into_its_paragraph_ends_where_it_ends(self):
        page = Page().text(72, 100, "The mill. ", "bold").text(120, 100, "It stood where the road")
        page.lines(72, 114, ["turned, and nobody who walked it that morning thought to ask", "where it meant to end."])
        book = self.convert(page, *book_pages(4))
        self.assertNotIn("The mill", " ".join(self.texts(book, "h")))
        self.assertTrue(self.texts(book)[0].startswith("<b>The mill. </b>It stood where the road turned, and nobody"),
                        self.texts(book)[0])

    def test_one_that_takes_two_lines_is_not_cut_in_two(self):
        page = Page().text(72, 100, "The mill, the inn and the three poplars", "bold").text(72, 114, "by the road. ", "bold")
        page.text(141, 114, "They stood where it turned,")
        page.lines(72, 128, ["and nobody who walked it that morning", "thought to ask where it meant to end."])
        book = self.convert(page, *book_pages(4))
        self.assertTrue(self.texts(book)[0].startswith("<b>The mill, the inn and the three poplars by the road. </b>They"),
                        self.texts(book)[0])

    def test_words_written_last_are_put_back_into_their_line(self):
        """As programs do that write a page one typeface at a time."""
        page = Page().text(72, 100, "The road ").text(158, 100, " go on, whatever they said of it at the mill,")
        page.text(72, 114, "and nobody who walked it that morning had thought to ask where it meant")
        page.text(72, 128, "to end.").text(72, 170, PROSE[0])
        page.text(112.6, 100, "MUST NOT", "bold", 9)
        book = self.convert(page, *book_pages(4))
        self.assertTrue(self.texts(book)[0].startswith("The road <b>MUST NOT</b> go on, whatever they said"),
                        self.texts(book)[0])

    def test_a_caption_in_a_narrow_margin_stays_out_of_the_text(self):
        page = Page()
        for number, words in enumerate(("Figure 1 The mill", "in the spring, seen", "from over the road.")):
            page.text(385, 114 + 14 * number, words, size=8)
        page.lines(72, 100, PROSE + PROSE)
        book = self.convert(page, *book_pages(4))
        self.assertIn(WORDS + " " + WORDS, self.texts(book))

    def test_lists_and_programs_are_no_tables(self):
        page = Page()
        for number, words in enumerate(("The mill by the road", "The inn", "The three poplars behind it")):
            page.text(72, 100 + 16 * number, "o", "mono").text(100, 100 + 16 * number, words)
        for number, (code, remark) in enumerate((("walk(road);", "// past the mill"), ("rest(inn);", "// until noon"),
                                                 ("look(sea);", "// at the end"))):
            page.text(72, 200 + 14 * number, code, "mono", 10).text(220, 200 + 14 * number, remark, "mono", 10)
        page.lines(72, 280, PROSE)
        book = self.convert(page, *book_pages(4))
        self.assertNotIn("img", [block["k"] for block in book.blocks])
        listing = next(block["t"] for block in book.blocks if block["k"] == "pre")
        self.assertEqual([line.index("//") for line in listing.split("\n")[:3]], [25, 25, 25])

    def test_a_table_does_not_take_in_the_column_beside_it(self):
        page = Page()
        for number in range(6):
            for x, words in ((60, "%d" % (1990 + number)), (110, "$%d,000" % number), (160, "$%d,500" % number)):
                page.text(x, 120 + 14 * number, words, size=9)
        for number in range(12):
            page.text(240, 110 + 12 * number, "the road went on, as roads do,", size=9)
            page.text(410, 110 + 12 * number, "past the mill and the poplars", size=9)
        page.box(410, 262, 20, 20)
        book = self.convert(page, *book_pages(4))
        self.assertIn("the road went on, as roads do,", " ".join(self.texts(book)))
        self.assertIn("past the mill and the poplars", " ".join(self.texts(book)))
        self.assertNotIn("1993", " ".join(self.texts(book)))

    def test_words_set_larger_do_not_break_a_paragraph(self):
        page = Page().lines(72, 100, PROSE[:3])
        page.text(72, 142, "and it was here, at the very edge of it all, that", "bold", 13)
        page.text(72, 156, "they stopped, for the road went no further.")
        book = self.convert(page, *book_pages(4))
        self.assertIn("rain that had <b>and it was here, at the very edge of it all, that </b>they stopped",
                      self.texts(book)[0])

    def test_a_long_sentence_set_large_is_no_heading(self):
        page = Page().text(72, 60, "The first of the days", "sans", 20)
        page.text(90, 100, "Nobody who walked it that morning thought to ask where it meant.", "italic", 14)
        page.lines(72, 140, PROSE)
        book = self.convert(page, *book_pages(4))
        self.assertNotIn("Nobody", " ".join(self.texts(book, "h")))
        quoted = next(block for block in book.blocks if "Nobody who walked it" in block["t"])
        self.assertEqual((quoted["k"], quoted.get("q")), ("p", 1))

    def test_capitals_set_wide_apart_are_words(self):
        page = Page().text(72, 60, "A   C H R O N I C L E   O F   T H AT   R O A D", "sans", 16).lines(72, 100, PROSE)
        book = self.convert(page, *book_pages(4))
        self.assertEqual(self.texts(book, "h")[0], "A CHRONICLE OF THAT ROAD")

    def test_blanks_are_put_back_after_stops_set_tight(self):
        said = self.spaced(["He went out.<b>The road</b> was dry,the mill still &lt;so&gt;they say.", "Nobody saw Mill Lane.",
                            "MillLane was shut.Mill Lane is open.", "See www.mill.org/Road.html,it says:The end."] * 10)
        self.assertEqual(said[:4], ["He went out. <b>The road</b> was dry, the mill still &lt;so&gt;they say.",
                                    "Nobody saw Mill Lane.", "Mill Lane was shut. Mill Lane is open.",
                                    "See www.mill.org/Road.html,it says: The end."])

    def test_a_document_that_has_them_is_left_as_it_is(self):
        lines = ["He went out. The road was dry."] * 90 + ["Set System.Out before MillLane."] * 5
        self.assertEqual(self.spaced(lines), lines)

    def spaced(self, lines):
        font = poppler.Font(11, "Times", "#000000")
        page = poppler.Page(1, 612, 792, [poppler.Span(72, 100, 400, 112, font, line) for line in lines])
        layout.space_stops([page])
        return [span.markup for span in page.spans]

    def test_joined_letters_are_spelled_out(self):
        self.assertEqual(poppler.spelled_out("\ufb01eld and co\ufb00ee, o\ufb03ce"), "field and coffee, office")

    def test_a_sentence_goes_on_in_brackets_and_in_small_capitals(self):
        page = Page().lines(72, 100, PROSE[:2] + ("to end and what it was, or had been, once", "(Chapter 5) they said."))
        page.lines(72, 200, PROSE[:2]).text(72, 228, "PERHAPS.", size=10)
        texts = self.texts(self.convert(page, *book_pages(4)))
        self.assertTrue(texts[0].endswith("once (Chapter 5) they said."), texts[0])
        self.assertTrue(texts[1].endswith("where it meant PERHAPS."), texts[1])

    def test_a_line_that_starts_where_others_do_is_not_centred(self):
        page = Page().lines(72, 100, PROSE)
        page.text(145.2, 200, "In the middle of the page, by chance.")
        page.text(145.2, 230, "And so.").text(145.2, 260, "Longer, as it happens, than the one before.")
        page.text(196.8, 330, "Truly centred")
        centred = [block["t"] for block in self.convert(page, *book_pages(4)).blocks if block.get("a") == "c"]
        self.assertEqual(centred, ["Truly centred"])

    def test_an_initial_is_not_a_list(self):
        page = Page().lines(72, 100, PROSE).lines(72, 176, ["M. Minkoff wrote to say so."])
        page.lines(72, 210, ["A. The first of them.", "B. The second of them.", "C. The third of them."], step=20)
        book = self.convert(page)
        self.assertIn("M. Minkoff wrote to say so.", self.texts(book))
        self.assertEqual([block["m"] for block in book.blocks if block["k"] == "li"], ["A.", "B.", "C."])

    def test_the_sign_of_a_note_is_the_link(self):
        first = Page().lines(72, 100, ["The road went on.* Nobody walked it that day."]).link(72, 100, 230, 2)
        text = self.texts(self.convert(first, Page().text(72, 100, "* As was said of it then.")))[0]
        self.assertRegex(text, r'^The road went on\.<a href="b:\d+">\*</a> Nobody walked it that day\.$')

    def test_a_link_over_two_lines_keeps_the_blank_between_them(self):
        first = Page().text(72, 100, "The road went on, as roads do, past the mill and the poplars and the ")
        first.text(72, 114, "barley, to the sea.").link(72, 100, 330, 2).link(72, 114, 90, 2)
        text = self.texts(self.convert(first, *book_pages(4)))[0]
        self.assertIn("the poplars and the barley, to the sea", re.sub("<[^>]*>", "", text))

    def test_the_number_of_a_note_is_the_link(self):
        first = Page().text(72, 100, "The road went on.").text(157, 95, "1", size=6)
        first.text(166, 100, "Nobody walked it that day.").link(72, 100, 160, 2)
        text = self.texts(self.convert(first, Page().text(72, 100, "1 As was said of it then.")))[0]
        self.assertRegex(text, r'^The road went on\. ?<a href="b:\d+">¹</a> Nobody walked it that day\.$')

    def test_the_entries_of_a_list_of_contents_stay_apart(self):
        page = Page().text(72, 100, "Part 1 The Mill", "bold", 11).text(160, 100, "." * 90 + " 1")
        page.text(72, 114, "Chapter 1 The Three Poplars", "bold", 12).text(240, 114, "." * 62 + " 3")
        page.text(72, 128, "Chapter 2 The Barley", "bold", 12).text(200, 128, "." * 76 + " 9")
        text = [entry.replace("<b>", "").replace("</b>", "") for entry in self.texts(self.convert(page, *book_pages(4)))]
        self.assertEqual(text[:3], ["Part 1 The Mill … 1", "Chapter 1 The Three Poplars … 3", "Chapter 2 The Barley … 9"])

    def test_a_paragraph_that_begins_in_bold_goes_on_over_the_page(self):
        first = Page().text(72, 672, "Find someone to help at the mill, and do it before", "bold", 13)
        first.lines(72, 686, PROSE[:3])
        second = Page().lines(72, 80, ["not yet come, and the dust lay white."])
        text = self.texts(self.convert(first, second, *book_pages(4)))[0]
        self.assertTrue(text.endswith("a smell of rain that had not yet come, and the dust lay white."), text)

    def test_links(self):
        first = Page().lines(72, 100, PROSE).text(72, 200, "See the last page.").link(72, 200, 90, 2) \
            .text(72, 230, "or the site").link(72, 230, 60, "https://example.org/walk")
        second = Page().lines(72, 100, PROSE)
        book = self.convert(first, second)
        last = next(n for n, block in enumerate(book.blocks) if n > 0 and block["t"] == WORDS)
        said = " ".join(self.texts(book))
        self.assertIn('<a href="b:%d">See the last page</a>.' % last, said)
        self.assertIn('<a href="https://example.org/walk">or the site</a>', said)


class ContentsTest(PdfCase):
    def test_from_the_outline(self):
        outline = [("Chapter 1", 1, [("A stop on the way", 2)]), ("Chapter 2", 3), ("Chapter 3", 5), ("Chapter 4", 7)]
        book = self.convert(*book_pages(), outline=outline)
        self.assertEqual([(entry["t"], entry["d"]) for entry in book.toc],
                         [("Chapter 1", 0), ("A stop on the way", 1), ("Chapter 2", 0), ("Chapter 3", 0),
                          ("Chapter 4", 0)])
        for entry in book.toc:
            if entry["t"].startswith("Chapter"):
                self.assertEqual(book.blocks[entry["b"]]["t"], entry["t"])

    def test_the_names_of_the_scans_are_no_contents(self):
        names = [("%04d_The_Long_Walk" % number, number) for number in range(1, 9)]
        book = self.convert(*book_pages(), outline=names)
        self.assertEqual([entry["t"] for entry in book.toc], ["Chapter 1", "Chapter 2", "Chapter 3", "Chapter 4"])

    def test_from_the_headings(self):
        book = self.convert(*book_pages())
        self.assertEqual([entry["t"] for entry in book.toc], ["Chapter 1", "Chapter 2", "Chapter 3", "Chapter 4"])
        self.assertEqual(book.sections, [entry["b"] for entry in book.toc])


class PictureTest(PdfCase):
    def test_a_figure_stands_where_it_stood(self):
        page = Page().lines(72, 100, PROSE).box(200, 200, 60, 90).box(270, 170, 60, 120) \
            .text(240, 310, "Figure 1. How far it is.", "italic", 9).lines(72, 350, PROSE)
        book = self.convert(page)
        self.assertEqual([block["k"] for block in book.blocks], ["p", "img", "p", "p"])
        picture = book.blocks[1]
        with open(picture["src"], "rb") as handle:
            found = images.sniff(handle.read())
        self.assertEqual((found.width, found.height), (picture["w"], picture["h"]))
        self.assertAlmostEqual(picture["w"] / picture["h"], 136 / 126, delta=0.08)
        self.assertNotIn("cut", picture)
        self.assertIn("How far it is", book.blocks[2]["t"])

    def test_a_frame_round_text_is_no_picture(self):
        page = Page().lines(72, 100, PROSE).frame(80, 180, 420, 60).lines(92, 200, PROSE[:3])
        self.assertNotIn("img", [block["k"] for block in self.convert(page).blocks])

    def test_half_a_frame_round_text_is_no_picture(self):
        page = Page().lines(72, 100, PROSE).lines(92, 200, PROSE[:3])
        page.box(300, 180, 200, 1).box(300, 240, 200, 1).box(499, 180, 1, 60)
        book = self.convert(page)
        self.assertNotIn("img", [block["k"] for block in book.blocks])
        self.assertIn(" ".join(PROSE[:3]), " ".join(self.texts(book)))

    def test_a_scan_is_shown_page_by_page(self):
        pages = [Page().scan(612, 792, pdfkit.printed()) for _ in range(3)]
        book = self.convert(*pages)
        self.assertEqual([block["k"] for block in book.blocks], ["img"] * 3)
        grey = pdfkit.printed()
        for block in book.blocks:
            self.assertGreaterEqual(len(block["cut"]), 20)
            self.assertEqual(block["cut"], sorted(set(block["cut"])))
            self.assertTrue(all(0 < cut < block["h"] for cut in block["cut"]))
        # Every cut runs through white. The picture is the printed part of
        # the page and a little round it.
        picture = book.blocks[0]
        inked = [y for y in range(792) if 30 in grey[y * 612:(y + 1) * 612]]
        scale = (inked[-1] + 1 - inked[0] + 6) / picture["h"]
        for cut in picture["cut"]:
            y = round(inked[0] - 3 + cut * scale)
            self.assertNotIn(30, grey[y * 612:(y + 1) * 612])

    def spreads(self, *shapes):
        return [Page(820, 600).scan(820, 600, pdfkit.spread(**shape)) for shape in shapes]

    def test_an_open_book_is_shown_a_page_at_a_time(self):
        book = self.convert(*self.spreads({}, {"right": 6}, {"left": 0}, {}))
        pictures = [block for block in book.blocks if block["k"] == "img"]
        # The left page of the third has nothing on it.
        self.assertEqual([block["alt"] for block in pictures],
                         ["Page 1", "Page 1", "Page 2", "Page 2", "Page 3", "Page 4", "Page 4"])
        for block in pictures:
            self.assertGreater(block["h"], 0.3 * block["w"])
            self.assertGreaterEqual(block["w"], 1200)

    def test_one_wide_page_is_not_cut_in_two(self):
        book = self.convert(*self.spreads({}), *[Page().scan(612, 792, pdfkit.printed()) for _ in range(5)])
        self.assertEqual(len(book.blocks), 6)

    def test_lines_that_slope_can_still_be_parted(self):
        book = self.convert(*self.spreads(*[{"slope": 0.05}] * 4))
        for block in book.blocks:
            edges = [0] + block["cut"] + [block["h"]]
            self.assertLess(max(b - a for a, b in zip(edges, edges[1:])), 0.25 * block["h"])

    def test_a_page_set_sideways_is_turned(self):
        page = Page()
        for line in range(12):
            page.upwards(100 + 30 * line, 700, "Allied Chemical and the rest of them, %d of the lot" % line)
        book = self.convert(*book_pages(4), page)
        block = book.blocks[-1]
        self.assertEqual((block["k"], block["turn"]), ("img", 1))
        with open(block["src"], "rb") as handle:
            data = handle.read()
        self.assertIn(b"Exif", data[:40])
        stored = images.sniff(data)
        self.assertEqual((block["w"], block["h"]), (stored.height, stored.width))

    def test_a_table_between_rules_is_shown_whole(self):
        page = Page().lines(72, 100, PROSE).text(72, 178, "Table 1 The poplars and their heights", "bold")
        for y in (182, 206, 330):
            page.box(72, y, 400, 0.6)
        page.text(200, 200, "Height").text(300, 200, "Girth").text(400, 200, "Age")
        for row in range(7):
            page.text(72, 222 + 16 * row, "Poplar %d" % row).text(200, 222 + 16 * row, "%d.4  %d.1" % (row, row))
            page.text(400, 222 + 16 * row, "9%d" % row)
        page.text(72, 341, "a Measured in the spring of the year.", size=8).lines(72, 380, PROSE)
        book = self.convert(page)
        self.assertEqual([block["k"] for block in book.blocks if block["k"] in ("img", "tbl")], ["img"])
        words = " ".join(self.texts(book))
        self.assertIn("The poplars and their heights", words)
        self.assertNotIn("Girth", words)

    def test_the_names_over_a_tables_columns_are_in_it(self):
        page = Page().lines(72, 100, PROSE)
        columns = (74, 200, 300, 400)
        for x, words in zip(columns, ("Tree", "Height", "Girth", "Age")):
            page.text(x, 181, words, "bold")
        page.text(74, 168, "Kind of", "bold")
        for row in range(7):
            page.frame(72, 197 + 16 * row, 400, 16)
            for x, words in zip(columns, ("Poplar %d" % row, "%d.4" % row, "%d.1" % row, "9%d" % row)):
                page.text(x, 209 + 16 * row, words)
        page.lines(72, 350, PROSE)
        book = self.convert(page, *book_pages(4))
        self.assertEqual([block["k"] for block in book.blocks[:3]], ["p", "img", "p"])
        words = " ".join(block["t"] for block in book.blocks if "t" in block)
        self.assertNotIn("Girth", words)
        self.assertNotIn("Kind of", words)

    def test_tables_are_parted_at_their_captions(self):
        page = Page()

        def table(number, top, rows, closed=True):
            page.text(72, top, "Table %d The poplars of the %d. field" % (number, number), "bold")
            for y in (top + 4, top + 20) + ((top + 28 + 16 * rows,) if closed else ()):
                page.box(72, y, 400, 0.6)
            for x, words in ((74, "Name"), (200, "Height"), (300, "Girth"), (400, "Age")):
                page.text(x, top + 16, words)
            for row in range(rows):
                for x, words in ((74, "Poplar %d" % row), (200, "%d.4" % row), (300, "%d.1" % row), (400, "9%d" % row)):
                    page.text(x, top + 34 + 16 * row, words)

        table(1, 100, 5)
        table(2, 250, 5)
        # The last goes on overleaf, and has no rule under it.
        table(3, 400, 9, closed=False)
        book = self.convert(page, *book_pages(4))
        kinds = [block["k"] for block in book.blocks[:6]]
        self.assertEqual(kinds, ["p", "img"] * 3)
        self.assertNotIn("Poplar", " ".join(self.texts(book)))
        self.assertIn("The poplars of the 3. field", book.blocks[4]["t"])

    def test_the_whole_of_a_caption_is_text(self):
        page = Page().lines(72, 100, PROSE).box(72, 200, 60, 90).box(150, 220, 60, 70)
        page.lines(72, 304, ["Figure 1 The mill and the", "three poplars behind it, as", "seen from the road."], size=9, step=11)
        page.lines(72, 380, PROSE)
        book = self.convert(page, *book_pages(4))
        self.assertIn("Figure 1 The mill and the three poplars behind it, as seen from the road.", self.texts(book))
        picture = next(block for block in book.blocks if block["k"] == "img")
        self.assertLess(picture["h"] / picture["w"], 0.8)

    def test_pages_that_ask_not_to_be_copied_are_shown_as_they_are(self):
        path = self.make(Page().lines(72, 100, PROSE), copying=False)
        book = pdf.convert(path, self.out)
        self.assertEqual([block["k"] for block in book.blocks], ["img"])
        self.assertGreaterEqual(len(book.blocks[0]["cut"]), 1)

    def test_nothing_is_left_behind(self):
        self.convert(Page().box(100, 100, 200, 200))
        self.assertEqual(sorted(os.listdir(self.out)), ["img"])
        self.assertEqual([name for name in os.listdir(os.path.join(self.out, "img")) if name.startswith(".")], [])


class MetaTest(PdfCase):
    def test_what_the_file_declares(self):
        meta = pdf.read_meta(self.make(Page().lines(72, 100, PROSE), title="The Long Walk",
                                       author="Ann Walker; Bo Reed"))
        self.assertEqual((meta.title, meta.authors), ("The Long Walk", ["Ann Walker", "Bo Reed"]))
        self.assertIsNotNone(images.sniff(meta.cover))

    def test_as_a_library_writes_it(self):
        meta = pdf.read_meta(self.make(Page(), title="The Long Walk : a history : being an account",
                                       author="Walker, Ann B. (Ann Brown), 1901-1990"))
        self.assertEqual((meta.title, library.display_author(meta.authors)), ("The Long Walk: a history", "Ann B. Walker"))

    def test_a_title_no_person_wrote(self):
        page = Page().text(72, 100, "On Walking", "sans", 28).lines(72, 160, PROSE)
        for declared, name, expected in (
                ("Microsoft Word - draft_final.doc", "the long walk.pdf", "the long walk"),
                ("untitled", "10.1234.5678.pdf", "On Walking"),
                ("", "10.1234.5678.pdf", "On Walking")):
            with self.subTest(declared):
                self.assertEqual(pdf.read_meta(self.make(page, name=name, title=declared)).title, expected)

    def test_files_that_cannot_be_opened(self):
        locked = self.make(Page().lines(72, 100, PROSE), name="locked.pdf", password="mill")
        damaged = os.path.join(self.root, "damaged.pdf")
        with open(damaged, "wb") as handle:
            handle.write(b"%PDF-1.4\nnothing that makes sense")
        for path, code, word in ((locked, "unsupported", "password"),
                                 (damaged, "corrupt", "damaged")):
            for read in (pdf.read_meta, lambda path: pdf.convert(path, self.out)):
                with self.subTest(path), self.assertRaises(ReaderError) as caught:
                    read(path)
                self.assertEqual(caught.exception.code, code)
                self.assertIn(word, caught.exception.message)


class LibraryTest(PdfCase):
    def scan(self):
        return {entry["title"]: entry for entry in library.scan([self.root], self.out)["books"]}

    def test_opens_like_any_other_book(self):
        path = self.make(*book_pages(), title="The Long Walk")
        entry = self.scan()["The Long Walk"]
        self.assertEqual((entry["format"], entry["external"], entry["error"]), ("pdf", False, ""))
        self.assertTrue(os.path.isfile(entry["cover"]))
        opened = library.open_book(path, self.out)
        self.assertEqual((opened["key"], opened["cached"]), (entry["key"], False))
        self.assertTrue(library.open_book(path, self.out)["cached"])
        self.assertEqual(len(library.info(path)["toc"]), 4)

    def test_one_with_a_password_is_left_to_the_viewer(self):
        self.make(Page().lines(72, 100, PROSE), name="locked.pdf", password="mill")
        entry = self.scan()["locked"]
        self.assertEqual((entry["external"], entry["error"]), (True, ""))

    def test_a_second_scan_runs_nothing(self):
        self.make(*book_pages(), title="The Long Walk")
        first = self.scan()
        with mock.patch.object(poppler.subprocess, "Popen", side_effect=AssertionError("poppler was run")):
            self.assertEqual(self.scan(), first)

    def test_without_poppler_it_is_left_to_the_viewer(self):
        path = self.make(*book_pages(), title="The Long Walk", name="walk.pdf")
        with mock.patch.object(poppler, "available", return_value=False):
            entry = self.scan()["walk"]
            self.assertEqual((entry["external"], entry["error"], entry["cover"]), (True, "", ""))
            with self.assertRaises(ReaderError) as caught:
                library.open_book(path, self.out)
            self.assertIn("poppler", caught.exception.message)
            self.assertTrue(library.info(path)["external"])
        # What an earlier Reader recorded does not outlast poppler's arrival.
        self.assertFalse(self.scan()["The Long Walk"]["external"])


class LayoutTest(unittest.TestCase):
    def test_readable(self):
        self.assertTrue(layout.readable(WORDS))
        self.assertTrue(layout.readable("Contents" + ". " * 300 + "7"))
        self.assertFalse(layout.readable(""))
        self.assertFalse(layout.readable(" " * 40))
        self.assertFalse(layout.readable("Kxf zrpw tq bnd ghl " * 40))


if __name__ == "__main__":
    unittest.main()
