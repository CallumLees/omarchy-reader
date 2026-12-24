import QtQuick
import QtTest
import Quickshell
import ReaderHarness

// Pages shown as they were printed: as wide as the column however tall, and
// turned past between two lines of print. And the way out of a PDF, into the
// system's own viewer.
Item {
  id: root
  width: 1280
  height: 900

  readonly property string plugin: Quickshell.opt("plugin", "")
  readonly property string shots: Quickshell.opt("shots", "")

  BarHost {
    id: host
    anchors.fill: parent
    pluginDir: root.plugin
  }

  function find(item, name) {
    if (!item) return null
    if (String(item).indexOf(name) === 0 && item.visible) return item
    var kids = item.children || []
    for (var i = 0; i < kids.length; i++) {
      var hit = find(kids[i], name)
      if (hit) return hit
    }
    return null
  }

  function findList(item) {
    if (!item) return null
    if (item.restoring !== undefined && typeof item.track === "function") return item
    var kids = item.children || []
    for (var i = 0; i < kids.length; i++) {
      var hit = findList(kids[i])
      if (hit) return hit
    }
    return null
  }

  TestCase {
    name: "Pdf"
    when: windowShown

    readonly property var service: host.service
    readonly property var widget: host.widget
    property var reader: null
    property var list: null
    property string folder: ""

    function shot(name) {
      if (!root.shots) return
      wait(250)
      var done = false
      host.card.grabToImage(function(result) {
        result.saveToFile(root.shots + "/" + name + ".png")
        done = true
      })
      tryVerify(function() { return done }, 5000)
    }

    // Whether `y` runs between two lines of print, or two blocks. The
    // stand-in's sheets are 40 pixels a line, the upper 24 of them black.
    function betweenLines(y) {
      var index = list.indexAt(list.width / 2, y - 0.5)
      if (index < 0) return true
      var item = list.itemAtIndex(index)
      var inside = y - item.y - item.gap
      if (inside < 0.5 || Math.abs(y - item.y - item.height) < 0.5) return true
      if (!item.sheet) return item.textual
      var at = (inside * item.block.h / item.bodyHeight) % 40
      return at >= 24 || at < 0.5
    }

    function initTestCase() {
      verify(root.plugin !== "", "pass plugin=<repository root>")
      tryVerify(function() { return host.service !== null }, 5000)
      host.service.backendCommand = ["python3", "-B", root.plugin + "/tests/qml/fake_reader.py"]
      tryVerify(function() { return host.widget !== null && host.service.storeReady }, 5000)
      widget.open()
      tryVerify(function() { return service.books.length === 9 }, 8000)
      folder = service.books[0].path.replace(/\/[^\/]*$/, "")
      service.openBook(folder + "/sheets.pdf", "Printed Sheets")
      tryVerify(function() { return service.hasBook }, 8000)
      reader = root.find(host.popouts[0], "ReaderView")
      list = root.findList(reader)
      verify(reader !== null && list !== null)
      wait(300)
    }

    function test_1_a_sheet_is_as_wide_as_the_column() {
      var item = list.itemAtIndex(0)
      verify(item.sheet)
      var scale = Math.min(1, item.width / item.block.w)
      fuzzyCompare(item.bodyHeight, item.block.h * scale, 1)
      verify(item.bodyHeight > list.height, "the sheet is taller than the page")
      // Any other picture still has to fit.
      service.jumpTo(3)
      wait(200)
      var plain = list.itemAtIndex(3)
      verify(!plain.sheet)
      verify(plain.bodyHeight <= list.height * 0.85 + 1)
      service.jumpTo(0)
      service.trail = []
      wait(200)
      shot("50-sheet")
    }

    function test_2_pages_turn_between_lines_of_print() {
      if (!service.paged) keyClick("p")
      tryVerify(function() { return reader.paged }, 2000)
      wait(400)
      var tops = []
      for (var i = 0; i < 40; i++) {
        verify(betweenLines(list.contentY), "page " + i + " starts between two lines")
        verify(reader.bookEndsBy(reader.pageBottom) || betweenLines(reader.pageBottom),
               "page " + i + " ends between two lines")
        verify(reader.pageBottom - list.contentY > list.height * 0.4 || service.posBlock >= 2,
               "page " + i + " is not left mostly empty")
        tops.push(service.posBlock + ":" + service.posFraction.toFixed(4))
        if (reader.bookEndsBy(reader.pageBottom)) break
        keyClick(Qt.Key_Right)
        wait(60)
      }
      verify(tops.length > 4 && tops.length < 40, tops.length + " pages")
      shot("51-sheet-pages")
      for (var j = tops.length - 2; j >= 0; j--) {
        keyClick(Qt.Key_Left)
        wait(60)
        compare(service.posBlock + ":" + service.posFraction.toFixed(4), tops[j])
      }
    }

    function test_3_a_place_inside_a_sheet_is_kept() {
      keyClick(Qt.Key_Right)
      wait(200)
      var block = service.posBlock
      var fraction = service.posFraction
      verify(fraction > 0)
      keyClick("+")
      wait(700)
      compare(service.posBlock, block)
      fuzzyCompare(service.posFraction, fraction, 0.05)
      verify(betweenLines(list.contentY))
      keyClick("0")
      keyClick("p")
      tryVerify(function() { return !reader.paged }, 2000)
      wait(500)
    }

    function test_4_the_original_opens_in_the_viewer() {
      compare(service.originalPath, folder + "/sheets.pdf")
      var asked = Quickshell.execLog.length
      keyClick("o")
      compare(Quickshell.execLog.length, asked + 1)
      compare(Quickshell.execLog[asked], ["xdg-open", folder + "/sheets.pdf"])
      tryVerify(function() { return !widget.opened }, 3000)
      widget.open()
      tryVerify(function() { return widget.opened && service.hasBook }, 3000)
      wait(300)
    }

    function test_5_so_does_one_that_reader_cannot_show() {
      service.openBook(folder + "/broken.pdf", "Broken")
      tryVerify(function() { return service.openError !== "" }, 8000)
      shot("52-pdf-error")
      var asked = Quickshell.execLog.length
      keyClick("o")
      compare(Quickshell.execLog[asked], ["xdg-open", folder + "/broken.pdf"])
      tryVerify(function() { return !widget.opened }, 3000)
      widget.open()
      tryVerify(function() { return widget.opened }, 3000)
      wait(300)
    }

    function test_6_other_books_have_no_original_to_open() {
      service.openBook(folder + "/walden.epub", "Walden")
      tryVerify(function() { return service.hasBook && service.bookTitle.indexOf("Walden") === 0 }, 8000)
      compare(service.originalPath, "")
      var asked = Quickshell.execLog.length
      keyClick("o")
      wait(200)
      compare(Quickshell.execLog.length, asked)
      verify(widget.opened)
    }

    // A long scan of a book takes minutes: it says so, and nobody who picks
    // another meanwhile has to wait for it.
    function test_9_a_slow_book_gives_way_to_the_next() {
      var fake = root.plugin + "/tests/qml/fake_reader.py"
      if (service.view !== "library") service.showLibrary()
      widget.open()
      tryVerify(function() { return service.books.length > 2 && !service.scanning }, 8000)
      var good = service.books.filter(function(book) { return !book.error && !book.external && book.path !== service.bookPath })
      service.backendCommand = ["python3", "-B", fake, "--slow"]
      service.openBook(good[0].path, good[0].title)
      verify(service.opening)
      verify(!reader.slow)
      tryVerify(function() { return reader.slow }, 9000)
      shot("pdf-slow")
      service.backendCommand = ["python3", "-B", fake]
      service.openBook(good[1].path, good[1].title)
      verify(!reader.slow || service.opening)
      tryVerify(function() { return service.hasBook && service.bookTitle === good[1].title }, 6000)
      verify(!reader.slow)
      compare(service.openError, "")
    }
  }
}
