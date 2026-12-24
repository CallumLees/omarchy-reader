# Reader

A minimal ebook and PDF reader for the Omarchy bar. A library of your books, a table of contents that just works, and it remembers where you were so you can pick up where you last left off.


![The library, a book and its contents](preview.png)

Plugin id: `clumzeez.reader`.

## Install

```sh
omarchy plugin add https://github.com/CallumLees/omarchy-reader.git --enable
```

Move it with `omarchy bar move clumzeez.reader --after <widget-id>`.

Reader needs nothing beyond what Omarchy already ships: the reader is plain
QML, the book converter is Python's standard library, and PDFs are read with
the Poppler tools that come with Omarchy's document viewer.

To open or close Reader from the keyboard, add a line to
`~/.config/hypr/bindings.lua`, with a chord nothing else uses

```lua
o.bind("SUPER + CTRL + G", "Reader", "omarchy-shell shell toggle clumzeez.reader")
```

To take over a chord that is already bound, put `hl.unbind("…")` with the
same chord on the line before.

## Your books

Reader looks in `~/Books`, `~/Documents/Books`, `~/Documents/EPUB`,
`~/Documents/Ebooks` and `~/Calibre Library`, including their subfolders.
To use another folder, open the settings from the library and edit Book
folder. Leave it empty to go back to the folders above. The same choice from
a terminal:

```sh
omarchy bar set clumzeez.reader folder ~/path/to/books
```

Books are read where they are and never modified. Your place in each book
follows the book's content, not its file name: rename the file, move it to
another folder or replace its cover and Reader still opens it where you
stopped. Any jump — a chapter from the contents, a link, the start or the
end — can be undone with `Backspace`, so a slip of the finger never loses
your place.

To open a book that is not in the library:

```sh
omarchy-shell reader open ~/Downloads/some-book.epub
```

## Settings

`s` opens the settings over whatever you are looking at, as do the `Aa` above
a book and the gear above the library. They hold the size of the text,
scrolling or pages, and the colours: your Omarchy theme's, or paper by day or
by night. The page changes as you change them. Over the library they also
hold the book folder and three places to find free books.

`?` lists every key.

## Formats

| Format | |
|---|---|
| EPUB 2 and 3 (`.epub`, `.kepub.epub`) | read in Reader |
| Kindle (`.mobi`, `.azw`, `.azw3`, `.prc`) | read in Reader |
| FictionBook (`.fb2`, `.fb2.zip`, `.fbz`) | read in Reader |
| Plain text and single web pages (`.txt`, `.html`) | read in Reader |
| Comic archives (`.cbz`) | read in Reader, a page per picture |
| PDF (`.pdf`) | read in Reader; see below |
| DjVu | listed in the library, opened in your default viewer |

Books with DRM cannot be opened by any reader but the vendor's; Reader says
so instead of showing garbage. Font obfuscation, which many publishers use,
is not DRM and is fine.

Reader shows a book's words, pictures and structure in your shell's own
typeface and colours. It keeps what carries meaning — emphasis, headings,
verse, quotations, lists, tables, notes and their links — and drops the
publisher's fonts, colours and page furniture.

### PDFs

A PDF is a set of printed pages, with no word in it of what is a paragraph
or a heading. Reader works that out, so that a PDF reads like any other
book: text at your size and in your colours, lines and hyphens rejoined,
running heads and page numbers gone, chapters in the contents, links that
work. Figures, formulas and tables are cut out of the page and shown as they
were printed, after the text they followed: a table's columns seldom survive
being set again in another type at another width. Lists, contents pages and
programs stay text.

Some PDFs have no text to set again, or none that can be trusted: scans,
slides, pages in fonts that do not say what their letters are, and files
whose author has asked that their text not be taken out. Their pages are
shown as they were printed, as wide as the column, and still turn between
two lines. A scan of an open book is shown a page at a time, and a page
printed sideways is turned upright. The size of the text cannot be changed
in those, nor in a table.

It is a reconstruction, and now and then a page defeats it, mathematics
within a line most of all. `o` opens the PDF you are reading in your PDF
viewer. One with a password always opens there, since that is where you can
type it.

## Where things are kept

| | |
|---|---|
| Your place in each book, and the settings | `~/.local/state/omarchy/settings/reader.json` |
| Covers and converted books (safe to delete) | `~/.cache/omarchy-reader/` |

Nothing is ever written next to your books or inside the plugin. Should the
first file ever become unreadable, Reader sets it aside as
`reader.json.damaged` instead of writing over it.

## Update and remove

```sh
omarchy plugin update clumzeez.reader
omarchy plugin remove clumzeez.reader
```

After an update, restart the shell (`omarchy restart shell`) for the new
version to take effect; until then the popout says so instead of opening.
Removing the plugin leaves the locations above in place; delete them if you
want a clean slate.

## How it works

`Service.qml` runs once per shell and owns everything shared: the saved
state, the library, the open book. `BarWidget.qml` runs once per monitor and
is only a view onto it. Books are converted by `bin/reader`, a Python program
using only the standard library, into a flat list of blocks (paragraph,
heading, picture, …) that a `ListView` draws natively — no web engine. The
conversion happens in a separate process, so a large or broken book can
never stall the bar.

For a PDF that program runs Poppler's: `pdftohtml` says where every run of
letters stands, and `pdftoppm` draws the pages small, so that whatever is
left once the letters are wiped off them can be found and cut out. A book of
a few hundred pages takes some seconds the first time and none after that; a
long scan in colour can take some minutes, and says so while you wait. Every
rule is about how pages are set, never about one book: what is normal for a
document is measured from its own pages.

That process works within fixed bounds: two gigabytes of memory, a gigabyte
of pictures a book, 48 MB of converted text. A file built to exhaust the
machine is refused with a plain sentence; no real book comes near any of
them. The cache as a whole is kept under 1.5 GB by dropping the books opened
longest ago, which are simply converted again when next opened.

A reading position is the block at the top of the view, how far through
that block you are, and the block's opening words, so it survives changes to
the text size, the panel width and the converter itself.

Text is drawn by read-only text edits, the one text item that can say which
character is under a point; that is what selecting rests on. Their lines are
a fixed whole number of pixels apart, which is what lets a page be cut
between two of them.

## Licence

MIT. See `LICENSE` and `NOTICE.md`.
