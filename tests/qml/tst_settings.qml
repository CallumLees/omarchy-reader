import QtQuick
import QtTest
import Quickshell
import ReaderHarness

// The settings (over the library and over a book), the key sheet and the ways
// out to the desktop, by keyboard and by mouse. Nothing here runs a program:
// what would be opened or copied is only recorded.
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

  function find(item, name, skip) {
    var left = { n: skip || 0 }
    return findFrom(item, name, left)
  }

  function findFrom(item, name, left) {
    if (!item) return null
    if (String(item).indexOf(name) === 0 && item.visible) {
      if (left.n === 0) return item
      left.n--
    }
    var kids = item.children || []
    for (var i = 0; i < kids.length; i++) {
      var hit = findFrom(kids[i], name, left)
      if (hit) return hit
    }
    if (item.contentItem && item.contentItem !== item) {
      kids = item.contentItem.children || []
      for (var j = 0; j < kids.length; j++) {
        var inner = findFrom(kids[j], name, left)
        if (inner) return inner
      }
    }
    return null
  }

  // The first thing on show in `item` that answers to `test`.
  function showing(item, test) {
    if (!item.visible) return null
    if (test(item)) return item
    for (var i = 0; i < item.children.length; i++) {
      var hit = showing(item.children[i], test)
      if (hit) return hit
    }
    return null
  }

  TestCase {
    name: "Settings"
    when: windowShown

    readonly property var service: host.service
    readonly property var widget: host.widget
    property var content: null
    property var settings: null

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

    // It fades in, so it is not there to be found at once.
    function findMenu() {
      tryVerify(function() {
        settings = root.find(host.popouts[0], "SettingsMenu")
        return settings !== null
      }, 2000)
    }

    // Text on the menu, and a click on it.
    function word(text) {
      return root.showing(settings, function(item) { return item.text === text && item.elide !== undefined })
    }

    function click(text) {
      tryVerify(function() { return word(text) !== null }, 2000, "the menu says " + text)
      var item = word(text)
      mouseClick(item, item.width / 2, item.height / 2)
    }

    function goTo(stop) {
      verify(settings.stops.indexOf(stop) >= 0, "a stop called " + stop)
      keyClick(Qt.Key_Home)
      for (var guard = 0; settings.at !== stop && guard < 40; guard++) keyClick(Qt.Key_Down)
      compare(settings.at, stop)
    }

    function initTestCase() {
      verify(root.plugin !== "", "pass plugin=<repository root>")
      tryVerify(function() { return host.service !== null }, 5000)
      host.service.backendCommand = ["python3", "-B", root.plugin + "/tests/qml/fake_reader.py"]
      tryVerify(function() { return host.widget !== null && host.service.storeReady }, 5000)
      widget.open()
      tryVerify(function() { return service.books.length === 9 }, 8000)
      content = root.find(host.popouts[0], "PanelContent")
      verify(content !== null)
      keyClick("s")
      findMenu()
      keyClick("s")
      verify(!content.settingsOpen)
    }

    function test_1_s_opens_the_settings_over_the_library() {
      compare(content.view, "library")
      keyClick("s")
      verify(content.settingsOpen)
      // They hang over the library, which stays where it was.
      compare(content.view, "library")
      verify(root.find(content, "LibraryView") !== null)
      compare(settings.stops, ["size", "paged", "look", "folder", "open", "site0", "site1", "site2", "keys"])
      compare(settings.at, "size")
      keyClick(Qt.Key_Up)
      compare(settings.at, "size")
      keyClick(Qt.Key_Down)
      compare(settings.at, "paged")
      keyClick(Qt.Key_J)
      compare(settings.at, "look")
      keyClick(Qt.Key_End)
      compare(settings.at, "keys")
      keyClick(Qt.Key_Down)
      compare(settings.at, "keys")
      keyClick(Qt.Key_Up)
      compare(settings.at, "site2")
      keyClick(Qt.Key_Home)
      compare(settings.at, "size")
      var names = ["Text size", "Layout", "Colours", "Book folder", "Open in the file manager", "Free books",
                   "Global Grey", "Standard Ebooks", "Project Gutenberg", "Keyboard shortcuts"]
      for (var i = 0; i < names.length; i++) verify(word(names[i]) !== null, names[i])
      shot("30-settings")
    }

    function test_2_each_setting_changes_by_keyboard() {
      compare(settings.at, "size")
      var size = content.fontPx
      compare(word("Reset"), null)
      keyClick(Qt.Key_Right)
      compare(content.fontPx, size + 1)
      verify(word("Reset") !== null)
      keyClick(Qt.Key_Left)
      keyClick(Qt.Key_Left)
      compare(content.fontPx, size - 1)
      keyClick(Qt.Key_Return)
      compare(content.fontPx, size)
      keyClick("+")
      compare(content.fontPx, size + 1)
      keyClick("-")
      keyClick("-")
      compare(content.fontPx, size - 1)
      keyClick("0")
      compare(service.fontPx, 0)
      compare(content.fontPx, size)

      goTo("paged")
      compare(service.paged, false)
      keyClick(Qt.Key_Return)
      compare(service.paged, true)
      keyClick(Qt.Key_Space)
      compare(service.paged, false)
      keyClick(Qt.Key_Right)
      compare(service.paged, true)
      keyClick(Qt.Key_Right)
      compare(service.paged, true)
      keyClick(Qt.Key_Left)
      compare(service.paged, false)

      goTo("look")
      compare(service.look, "auto")
      keyClick(Qt.Key_Right)
      compare(service.look, "day")
      shot("31-settings-day")
      keyClick(Qt.Key_Right)
      compare(service.look, "night")
      shot("32-settings-night")
      keyClick(Qt.Key_Right)
      compare(service.look, "night")
      keyClick(Qt.Key_Return)
      compare(service.look, "auto")
      keyClick(Qt.Key_Left)
      compare(service.look, "auto")
    }

    function test_3_what_was_set_is_what_is_saved() {
      service.setSetting("paged", true)
      service.setSetting("look", "night")
      service.setSetting("look", "sepia")
      compare(service.look, "auto")
      service.setSetting("look", "night")
      var saved = JSON.parse(JSON.stringify(service.store))
      compare([saved.paged, saved.look], [true, "night"])
      compare(Object.keys(saved).sort(), ["books", "current", "fontPx", "look", "paged", "version", "view"])
      // A place saved afterwards keeps them.
      service.commit()
      compare([service.store.paged, service.store.look], [true, "night"])
      service.setSetting("paged", false)
      service.setSetting("look", "auto")
    }

    function test_4_the_letters_work_from_anywhere() {
      verify(content.settingsOpen)
      keyClick("d")
      compare(service.look, "day")
      compare(service.notice, "Day")
      keyClick("D")
      compare(service.look, "night")
      keyClick("d")
      compare(service.look, "auto")
      compare(service.notice, "Omarchy")
      keyClick("p")
      compare(service.paged, true)
      keyClick("P")
      compare(service.paged, false)
      // The search is under the menu, so going to it puts the menu away.
      keyClick("/")
      verify(!content.settingsOpen)
      verify(content.editing)
      keyClick(Qt.Key_Escape)
      verify(!content.editing)
      keyClick("s")
      verify(content.settingsOpen)
      keyClick("s")
      verify(!content.settingsOpen)
      keyClick("p")
      compare(service.paged, true)
      keyClick("p")
      compare(service.paged, false)
    }

    function test_5_escape_leaves_one_thing_at_a_time() {
      // The keys, from the menu's last line and by their own key.
      keyClick("s")
      keyClick(Qt.Key_End)
      keyClick(Qt.Key_Return)
      verify(content.keysOpen && !content.settingsOpen)
      keyClick(Qt.Key_Escape)
      verify(!content.keysOpen)
      keyClick("s")
      click("Keyboard shortcuts")
      verify(content.keysOpen && !content.settingsOpen)
      keyClick(Qt.Key_Escape)
      keyClick("s")
      keyClick("?")
      verify(content.keysOpen && !content.settingsOpen)
      shot("33-keys")
      keyClick(Qt.Key_Escape)
      verify(!content.keysOpen)
      compare(content.view, "library")
      keyClick("s")
      verify(content.settingsOpen)
      keyClick(Qt.Key_Escape)
      verify(!content.settingsOpen)
      verify(widget.opened)
      keyClick(Qt.Key_Escape)
      tryVerify(function() { return !widget.opened }, 3000)
      widget.open()
      tryVerify(function() { return widget.opened }, 3000)
      // Any key puts the sheet away without doing what it otherwise does.
      keyClick("?")
      verify(content.keysOpen)
      keyClick("s")
      verify(!content.keysOpen && !content.settingsOpen)
      keyClick(Qt.Key_F1)
      verify(content.keysOpen)
      keyClick(Qt.Key_Space)
      verify(!content.keysOpen)
      verify(!service.hasBook)
    }

    function test_6_the_folder_and_the_free_libraries_open_outside() {
      var before = Quickshell.execLog.length
      keyClick("s")
      goTo("open")
      keyClick(Qt.Key_Return)
      compare(Quickshell.execLog.length, before + 1)
      var asked = Quickshell.execLog[before]
      compare(asked[asked.length - 1], service.libraryFolder)
      verify(service.libraryFolder !== "")
      // The file manager is what the reader wants to see next.
      tryVerify(function() { return !widget.opened }, 3000)

      widget.open()
      tryVerify(function() { return widget.opened }, 3000)
      // It opens on the library, not on the settings it was left from.
      verify(!content.settingsOpen)
      keyClick("s")
      goTo("site0")
      keyClick(Qt.Key_Return)
      compare(Quickshell.execLog.length, before + 2)
      compare(Quickshell.execLog[before + 1], ["xdg-open", "https://www.globalgreyebooks.com/"])
      tryVerify(function() { return !widget.opened }, 3000)
      verify(!service.openSite("file:///etc/passwd"))
      verify(!service.openSite("javascript:alert(1)"))
      compare(Quickshell.execLog.length, before + 2)

      // The same by mouse, on another of them.
      widget.open()
      tryVerify(function() { return widget.opened }, 3000)
      keyClick("s")
      click("Standard Ebooks")
      compare(Quickshell.execLog.length, before + 3)
      compare(Quickshell.execLog[before + 2], ["xdg-open", "https://standardebooks.org/"])
      tryVerify(function() { return !widget.opened }, 3000)

      // o from the library does the same as the row.
      widget.open()
      tryVerify(function() { return widget.opened }, 3000)
      keyClick("o")
      compare(Quickshell.execLog.length, before + 4)
      tryVerify(function() { return !widget.opened }, 3000)
    }

    function test_7_by_mouse_over_the_library() {
      widget.open()
      tryVerify(function() { return widget.opened }, 3000)
      compare(content.view, "library")
      // The gear is at the right end of the header, and works both ways.
      mouseClick(content, content.width - 14, 16)
      verify(content.settingsOpen)
      mouseClick(content, content.width - 14, 16)
      verify(!content.settingsOpen)
      mouseClick(content, content.width - 14, 16)
      verify(content.settingsOpen)
      wait(200)

      click("Pages")
      compare(service.paged, true)
      compare(settings.at, "paged")
      click("Scrolling")
      compare(service.paged, false)
      click("Day")
      compare(service.look, "day")
      compare(settings.at, "look")
      click("Omarchy")
      compare(service.look, "auto")
      // Pressing the menu where there is nothing to press leaves it open.
      mouseClick(settings, settings.width / 2, 3)
      mouseClick(settings, settings.width / 2, 3, Qt.RightButton)
      verify(content.settingsOpen)
      // Moving the pointer brings the cursor along.
      var line = word("Project Gutenberg")
      mouseMove(line, 20, line.height / 2)
      mouseMove(line, 24, line.height / 2)
      compare(settings.at, "site2")

      // A press beside it puts it away, and opens no book.
      mouseClick(content, 60, 300)
      verify(!content.settingsOpen)
      wait(200)
      verify(!service.opening && !service.hasBook)
      compare(content.view, "library")
    }

    // After an update the widgets are new and the service, kept loaded, is
    // still the one from before, until the shell is restarted. Nothing is
    // built on it; the popout says what to do.
    function test_9_a_service_from_before_an_update_is_left_alone() {
      var real = host.service
      var old = Qt.createQmlObject(
        'import QtQuick; QtObject { property string view: "library"; property var books: []; property int asked: 0;'
        + ' function configure(a, b) { asked++ } function activate() { asked++ } function showLibrary() { asked++ }'
        + ' function commit() { asked++ } }', root)
      widget.close()
      tryVerify(function() { return !widget.opened }, 3000)
      host.service = old
      tryCompare(widget, "serviceFits", false, 2000)
      widget.open()
      tryVerify(function() { return widget.opened }, 3000)
      wait(200)
      verify(root.find(host.popouts[0], "PanelContent") === null)
      var said = root.find(host.popouts[0], "QQuickText")
      verify(said !== null && said.text.indexOf("omarchy restart shell") > 0, said ? said.text : "nothing shown")
      var keys = ["s", "p", "d", "b", "?", "]"]
      for (var i = 0; i < keys.length; i++) keyClick(keys[i])
      keyClick(Qt.Key_Right)
      keyClick(Qt.Key_Space)
      verify(widget.opened)
      keyClick(Qt.Key_Escape)
      tryVerify(function() { return !widget.opened }, 3000)
      mouseClick(widget, widget.width / 2, widget.height / 2, Qt.RightButton)
      tryVerify(function() { return widget.opened }, 3000)
      keyClick(Qt.Key_Escape)
      tryVerify(function() { return !widget.opened }, 3000)
      compare(old.asked, 0)

      host.service = real
      tryCompare(widget, "serviceFits", true, 2000)
      widget.open()
      tryVerify(function() { return widget.opened }, 3000)
      tryVerify(function() { return root.find(host.popouts[0], "PanelContent") !== null }, 3000)
      old.destroy()
    }

    function test_8_a_book_opening_leaves_the_settings() {
      keyClick("s")
      verify(content.settingsOpen)
      service.openBook(service.books[0].path, service.books[0].title)
      tryVerify(function() { return service.hasBook }, 8000)
      compare(content.view, "reader")
      verify(!content.settingsOpen)
      keyClick("s")
      verify(content.settingsOpen)
      keyClick(Qt.Key_Backspace)
      verify(!content.settingsOpen)
      compare(content.view, "reader")
      keyClick("s")
      keyClick("b")
      compare(content.view, "library")
      verify(!content.settingsOpen)
      keyClick("b")
      compare(content.view, "reader")
    }

    // Over a book the menu hangs beside the text, and what it does is seen
    // there at once.
    function test_8b_over_a_book_the_page_is_set_while_it_is_read() {
      compare(content.view, "reader")
      var page = root.find(content, "ReaderView")
      verify(page !== null)
      var size = content.fontPx
      // The Aa beside the contents, by mouse.
      mouseClick(content, content.width - 46, 16)
      verify(content.settingsOpen)
      compare(content.view, "reader")
      verify(page.visible)
      compare(settings.stops, ["size", "paged", "look", "keys"])
      compare(word("Book folder"), null)
      compare(word("Global Grey"), null)
      wait(200)

      var letters = root.showing(settings, function(item) { return item.step === 1 })
      mouseClick(letters, letters.width / 2, letters.height / 2)
      mouseClick(letters, letters.width / 2, letters.height / 2)
      compare(content.fontPx, size + 2)
      compare(page.fontPx, size + 2)
      shot("34-settings-over-a-book")
      click("Reset")
      compare(page.fontPx, size)
      compare(service.fontPx, 0)

      // The bar is dragged from one end to the other.
      var bar = root.showing(settings, function(item) { return item.preventStealing === true })
      mousePress(bar, 2, bar.height / 2)
      compare(page.fontPx, 8)
      compare(root.showing(settings, function(item) { return item.step === -1 }).live, false)
      mouseMove(bar, bar.width / 2, bar.height / 2)
      compare(page.fontPx, 24)
      mouseMove(bar, bar.width + 60, bar.height / 2)
      compare(page.fontPx, 40)
      compare(letters.live, false)
      mouseRelease(bar, bar.width + 60, bar.height / 2)
      mouseClick(letters, letters.width / 2, letters.height / 2)
      compare(page.fontPx, 40)
      keyClick("0")
      compare(page.fontPx, size)

      // Neither the wheel nor an arrow turns the page meanwhile.
      service.setSetting("paged", true)
      wait(300)
      var place = [service.posBlock, service.posFraction]
      mouseWheel(settings, settings.width / 2, 40, 0, -120)
      mouseWheel(content, 100, 500, 0, -120)
      keyClick(Qt.Key_Down)
      keyClick(Qt.Key_PageDown)
      wait(300)
      compare([service.posBlock, service.posFraction], place)
      compare(settings.at, "keys")
      service.setSetting("paged", false)

      // The buttons beside it work from the key sheet too, and put it away.
      keyClick("?")
      verify(content.keysOpen && !content.settingsOpen)
      mouseClick(content, content.width - 46, 16)
      verify(!content.keysOpen && content.settingsOpen)
      keyClick("?")
      mouseClick(content, content.width - 14, 16)
      verify(!content.keysOpen)
      compare(content.view, "contents")
      keyClick(Qt.Key_Escape)
      compare(content.view, "reader")
      keyClick("s")

      // The contents take its place; so does a press on the text.
      mouseClick(content, content.width - 14, 16)
      compare(content.view, "contents")
      verify(!content.settingsOpen)
      // From the contents too the page is there to be set.
      keyClick("s")
      verify(content.settingsOpen)
      compare(settings.stops.length, 4)
      keyClick(Qt.Key_Escape)
      compare(content.view, "contents")
      keyClick(Qt.Key_Escape)
      compare(content.view, "reader")
      keyClick("s")
      mouseClick(content, 100, 500)
      verify(!content.settingsOpen)
      verify(!page.hasSelection)
    }

    // On a short screen the menu is as tall as there is room for, and goes
    // along with the cursor.
    function test_8c_a_short_screen_is_scrolled() {
      service.showLibrary()
      keyClick("s")
      var whole = settings.height
      settings.room = 200
      compare(settings.height, 200)
      function inSight(text) {
        var item = word(text)
        var y = item.mapToItem(settings, 0, 0).y
        return y >= 0 && y + item.height <= settings.height
      }
      verify(inSight("Text size"))
      verify(!inSight("Keyboard shortcuts"))
      keyClick(Qt.Key_End)
      verify(inSight("Keyboard shortcuts"))
      goTo("look")
      verify(inSight("Colours") && inSight("Night"))
      keyClick(Qt.Key_Home)
      verify(inSight("Text size"))
      settings.room = Qt.binding(function() { return settings.parent.height - settings.y })
      compare(settings.height, whole)
      keyClick("s")
      service.showReader()
      compare(content.view, "reader")
    }

    // Named to sort after the other cases: it rewrites the saved folder and
    // puts the empty one back before it returns.
    function test_z_the_book_folder_can_be_changed() {
      host.settings = ({ fontSize: 15 })
      tryCompare(service, "configuredFontPx", 15)
      if (!widget.opened) {
        widget.open()
        tryVerify(function() { return widget.opened }, 3000)
      }
      content = root.find(host.popouts[0], "PanelContent")
      verify(content !== null)
      service.showLibrary()
      keyClick("s")
      verify(content.settingsOpen)
      findMenu()
      goTo("folder")
      verify(settings.folderShown !== "")
      verify(word(settings.folderShown) !== null)
      keyClick(Qt.Key_Return)
      tryVerify(function() { return settings.editingFolder && settings.folderField.activeFocus }, 2000)

      settings.folderField.text = "not a path"
      settings.commitFolder()
      verify(settings.editingFolder)
      compare(service.folder, "")
      compare(service.notice, "Use a path like ~/Books")

      settings.folderField.text = "~/Library/"
      keyClick(Qt.Key_Return)
      tryVerify(function() { return !settings.editingFolder }, 2000)
      compare(service.folder, "~/Library")
      compare(host.settings.folder, "~/Library")
      compare(host.settings.fontSize, 15)
      verify(word("~/Library") !== null)

      // A click makes the line a field too. Escape drops what was typed, and
      // only that; so does pressing something else.
      click("~/Library")
      tryVerify(function() { return settings.folderField.activeFocus }, 2000)
      compare(settings.folderField.text, "~/Library")
      settings.folderField.text = "/tmp/reader-books"
      keyClick(Qt.Key_Escape)
      tryVerify(function() { return !settings.editingFolder }, 2000)
      verify(content.settingsOpen)
      compare(service.folder, "~/Library")
      click("~/Library")
      settings.folderField.text = "/tmp/reader-books"
      click("Scrolling")
      verify(!settings.editingFolder)
      compare(service.folder, "~/Library")
      // The keys are the panel's again.
      keyClick(Qt.Key_Home)
      compare(settings.at, "size")

      goTo("folder")
      keyClick(Qt.Key_Return)
      tryVerify(function() { return settings.editingFolder }, 2000)
      settings.folderField.text = "   "
      keyClick(Qt.Key_Return)
      tryVerify(function() { return !settings.editingFolder }, 2000)
      compare(service.folder, "")
      compare(host.settings.folder, "")
      compare(host.settings.fontSize, 15)
      compare(service.notice, "Using the usual folders")

      host.settings = ({})
      tryCompare(service, "configuredFontPx", 0)
      compare(service.folder, "")
    }
  }
}
