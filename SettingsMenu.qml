import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Reader.js" as Reader

// The settings: a small sheet that hangs from the header over whatever is
// open, so that what a setting does is seen on the page while it is being
// changed. Over a book it holds how the page is set; over the library, also
// where the books are and where more can be had.
//
// One cursor is shared by keyboard and mouse, and stops at each thing in turn:
//
//   up / down      the thing above or below
//   left / right   change it
//   Enter, Space   step to its next value, edit the folder, or open it
//   in the folder  Enter keeps the path; Escape drops it
//
// Its colours are mixed from the page's own ink and paper. The kit's controls
// take theirs from the theme, which may fix them to one light colour; on the
// paper of the day look that cannot be seen.
Rectangle {
  id: menu

  property var service: null
  // The widget's saved shell.json entry, so a new folder keeps the other keys.
  property var barSettings: null
  // Whether it hangs over the library rather than over a book.
  property bool overLibrary: false
  property int fontPx: Style.font.subtitle
  // The size the text has when none has been chosen.
  property int standardPx: Style.font.subtitle
  // The most height there is for it; what does not fit is scrolled to.
  property real room: 100000
  property color paper: Commons.Color.popups.background
  property color fg: Commons.Color.foreground
  property color dim: Qt.darker(fg, 1.5)
  property color accent: Commons.Color.accent
  property string fontFamily: Style.font.family

  // The things the cursor stops at, from the top, and the one it is on.
  readonly property var stops: ["size", "paged", "look"]
    .concat(overLibrary ? ["folder", "open"].concat(Reader.FREE_LIBRARIES.map(function(site, i) { return "site" + i })) : [])
    .concat(["keys"])
  property string at: "size"

  // The folder is a line of text until Enter or a click makes it a field.
  property bool editingFolder: false
  readonly property alias folderField: pathField
  readonly property string folderShown: service
    ? Reader.tildePath(service.folder ? service.folder : service.libraryFolder, service.home) : ""

  // ---- colours: a sheet a little above the page, with wells sunk in it
  // A theme may let the desktop show through its panels; the sheet has words
  // under it, so it is solid.
  readonly property color ground: Qt.rgba(paper.r, paper.g, paper.b, 1)
  readonly property bool light: Util.luminance(ground) > 0.4
  readonly property color raised: light ? Util.mix(ground, Qt.color("#ffffff"), 0.55) : Util.mix(ground, fg, 0.055)
  readonly property color rule: Util.mix(raised, fg, 0.16)
  readonly property color edge: Util.mix(raised, fg, 0.34)
  readonly property color well: light ? Util.mix(raised, ground, 0.8) : ground
  readonly property color touched: Util.mix(well, accent, 0.10)
  readonly property color chosen: Util.mix(well, accent, 0.17)

  readonly property int line: Math.max(1, Style.spacing.hairline)
  readonly property int inset: Style.space(14)
  readonly property int gap: Style.space(10)

  // Something was opened outside the popout, which should get out of its way.
  signal handedOff()
  signal keysRequested()
  // The path field has given the keys back to the panel.
  signal editFinished()

  function reset() {
    cancelFolder()
    at = "size"
    sheet.contentY = 0
  }

  // ---- the folder

  // What the field starts with: the folder they set, or the one the books
  // are already being read from when they have not set one.
  function beginFolderEdit() {
    if (!service) return
    editingFolder = true
    pathField.text = folderShown
    pathField.selectAll()
    pathField.forceActiveFocus()
  }

  function cancelFolder() {
    if (!editingFolder) return
    editingFolder = false
    editFinished()
  }

  // Empty keeps the usual places. A relative path is refused and the field
  // stays, so a typo is corrected rather than scanned as the shell's cwd.
  function commitFolder() {
    if (!editingFolder || !service) return
    var next = Reader.folderSetting(pathField.text)
    if (next === null) {
      service.note("Use a path like ~/Books")
      return
    }
    editingFolder = false
    editFinished()
    if (next === String(service.folder || "")) return
    var entry = Reader.entryWithFolder(barSettings, next)
    service.configure(next, service.configuredFontPx)
    if (service.shell && typeof service.shell.updateEntryInline === "function")
      service.shell.updateEntryInline(service.pluginId, entry)
    service.note(next ? "Book folder updated" : "Using the usual folders")
  }

  // ---- the cursor

  function moveTo(stop) {
    at = stop
    for (var i = 0; i < column.children.length; i++) {
      var item = column.children[i]
      if (item.stop !== stop) continue
      if (item.y < sheet.contentY) sheet.contentY = item.y
      else if (item.y + item.height > sheet.contentY + sheet.height) sheet.contentY = item.y + item.height - sheet.height
    }
  }

  function moveCursor(delta) {
    moveTo(stops[Math.max(0, Math.min(stops.length - 1, stops.indexOf(at) + delta))])
  }

  function moveToEdge(last) {
    moveTo(stops[last ? stops.length - 1 : 0])
  }

  // Left and right: the value beside the one it has. The ends are ends.
  function adjust(direction) {
    if (!service) return
    if (at === "size") service.setFontPx(fontPx + direction)
    else if (at === "paged") service.setSetting("paged", direction > 0)
    else if (at === "look")
      service.setSetting("look", Reader.LOOKS[Math.max(0, Math.min(Reader.LOOKS.length - 1, Reader.LOOKS.indexOf(service.look) + direction))])
  }

  function activate() {
    if (!service) return
    if (at === "size") service.setFontPx(fontPx + 1)
    else if (at === "paged") service.togglePaged()
    else if (at === "look") service.cycleLook()
    else if (at === "folder") beginFolderEdit()
    else if (at === "keys") keysRequested()
    else if (at === "open") {
      if (service.openLibraryFolder()) handedOff()
    } else if (at.indexOf("site") === 0) {
      if (service.openSite(Reader.FREE_LIBRARIES[Number(at.substring(4))].url)) handedOff()
    }
  }

  implicitWidth: Style.space(316)
  height: Math.min(room, column.implicitHeight + border.width * 2)
  radius: Style.cornerRadius
  color: raised
  border.width: line
  border.color: edge

  // ---- parts

  component Label: Text {
    textFormat: Text.PlainText
    color: menu.fg
    font.family: menu.fontFamily
    font.pixelSize: Style.font.body
    elide: Text.ElideRight
  }

  // What takes the pointer. It brings the cursor along when it moves, not
  // when the sheet merely opens under it.
  component Touch: MouseArea {
    property string stop: ""
    anchors.fill: parent
    hoverEnabled: true
    cursorShape: Qt.PointingHandCursor
    onPositionChanged: menu.at = stop
    onPressed: {
      if (stop !== "folder") menu.cancelFolder()
      menu.at = stop
    }
  }

  // One stop of the cursor, as wide as the sheet. Where the cursor is, a mark
  // runs down the edge and the name is in the accent colour.
  component Stop: Item {
    default property alias content: inside.data
    property string stop: ""
    property int pad: Style.space(9)
    readonly property bool here: menu.at === stop

    width: column.width
    height: inside.height + pad * 2

    Rectangle {
      visible: parent.here
      y: inside.y
      width: Style.space(3)
      height: inside.height
      color: menu.accent
    }

    Touch {
      stop: parent.stop
      cursorShape: Qt.ArrowCursor
    }

    Item {
      id: inside
      x: menu.inset
      y: parent.pad
      width: parent.width - menu.inset * 2
      height: childrenRect.height
    }
  }

  // Something to set: its name, and under that what it can be.
  component Setting: Stop {
    id: setting

    default property alias controls: stack.data
    property alias aside: heading.data
    property string name: ""

    Column {
      id: stack
      width: parent.width
      spacing: menu.gap

      Item {
        id: heading
        width: parent.width
        height: title.implicitHeight

        Label {
          id: title
          text: setting.name
          font.bold: true
          color: setting.here ? menu.accent : menu.fg
        }
      }
    }
  }

  component Rule: Item {
    width: column.width
    height: Style.space(9)

    Rectangle {
      x: menu.inset
      width: parent.width - menu.inset * 2
      height: menu.line
      anchors.verticalCenter: parent.verticalCenter
      color: menu.rule
      // At a fractional scale a line falls between pixels; without this one
      // rule comes out twice as thick as the next.
      antialiasing: true
    }
  }

  // One value of a setting, side by side with the others.
  component Pill: Rectangle {
    id: pill

    property string text: ""
    property string stop: ""
    property bool current: false

    signal clicked()

    height: Style.space(32)
    radius: Style.cornerRadius
    color: current ? menu.chosen : (pillTouch.containsMouse ? menu.touched : menu.well)
    border.width: menu.line
    border.color: current || pillTouch.containsMouse ? menu.accent : menu.rule

    Label {
      anchors.centerIn: parent
      text: pill.text
      color: pill.current ? menu.accent : menu.fg
      font.bold: pill.current
    }

    Touch {
      id: pillTouch
      stop: pill.stop
      onClicked: pill.clicked()
    }
  }

  // The small A and the large one.
  component Letter: Rectangle {
    id: letter

    property int step: 1
    readonly property bool live: step < 0 ? menu.fontPx > Reader.SMALLEST_FONT : menu.fontPx < Reader.LARGEST_FONT
    readonly property bool lit: live && letterTouch.containsMouse

    width: Style.space(46)
    height: Style.space(36)
    radius: Style.cornerRadius
    opacity: live ? 1 : 0.4
    color: lit ? menu.touched : menu.well
    border.width: menu.line
    border.color: lit ? menu.accent : menu.rule

    Label {
      anchors.centerIn: parent
      text: "A"
      font.pixelSize: letter.step < 0 ? Style.font.bodySmall : Style.font.heading + Style.space(3)
    }

    Label {
      anchors.right: parent.right
      anchors.rightMargin: Style.space(5)
      y: Style.space(1)
      text: letter.step < 0 ? "−" : "+"
      font.pixelSize: Style.font.bodySmall
    }

    Touch {
      id: letterTouch
      stop: "size"
      cursorShape: letter.live ? Qt.PointingHandCursor : Qt.ArrowCursor
      onClicked: if (letter.live && menu.service) menu.service.setFontPx(menu.fontPx + letter.step)
    }
  }

  // A line that leads somewhere else.
  component Way: Stop {
    id: way

    property string text: ""
    property string note: ""
    property string mark: ""

    pad: Style.space(6)

    Column {
      width: parent.width - Style.space(24)
      spacing: Style.space(2)

      Label {
        width: parent.width
        text: way.text
        color: way.here ? menu.accent : menu.fg
      }

      Label {
        width: parent.width
        visible: way.note !== ""
        text: way.note
        color: menu.dim
        font.pixelSize: Style.font.caption
      }
    }

    Label {
      anchors.right: parent.right
      text: way.mark
      color: way.here ? menu.accent : menu.dim
    }

    Touch {
      parent: way
      stop: way.stop
      onClicked: menu.activate()
    }
  }

  // Nothing pressed or turned on the sheet reaches what is under it.
  MouseArea {
    anchors.fill: parent
    hoverEnabled: true
    acceptedButtons: Qt.AllButtons
    onPressed: menu.cancelFolder()
    onWheel: function(wheel) { wheel.accepted = true }
  }

  Flickable {
    id: sheet
    anchors.fill: parent
    anchors.margins: menu.line
    clip: true
    contentHeight: column.implicitHeight
    interactive: contentHeight > height
    boundsBehavior: Flickable.StopAtBounds

    Column {
      id: column
      width: sheet.width
      topPadding: Style.space(5)
      bottomPadding: Style.space(5)

      Setting {
        stop: "size"
        name: "Text size"

        aside: Label {
          anchors.right: parent.right
          visible: menu.fontPx !== menu.standardPx
          text: "Reset"
          color: resetTouch.containsMouse ? menu.fg : menu.accent

          Touch {
            id: resetTouch
            anchors.margins: -Style.space(6)
            stop: "size"
            onClicked: if (menu.service) menu.service.setFontPx(0)
          }
        }

        Item {
          width: parent.width
          height: smaller.height

          Letter {
            id: smaller
            step: -1
          }

          Label {
            anchors.centerIn: parent
            text: menu.fontPx + " px"
          }

          Letter {
            anchors.right: parent.right
            step: 1
          }
        }

        // Where the size is between the smallest and the largest, to be
        // dragged as well as read.
        Item {
          id: track
          width: parent.width
          height: Style.space(12)

          readonly property int span: Reader.LARGEST_FONT - Reader.SMALLEST_FONT

          Rectangle {
            anchors.verticalCenter: parent.verticalCenter
            width: parent.width
            height: Style.space(4)
            radius: height / 2
            color: menu.rule
          }

          Rectangle {
            anchors.verticalCenter: parent.verticalCenter
            width: Math.max(height, Math.round(track.width * (menu.fontPx - Reader.SMALLEST_FONT) / track.span))
            height: Style.space(4)
            radius: height / 2
            color: menu.accent

            Behavior on width {
              enabled: !trackTouch.pressed
              NumberAnimation { duration: Style.duration(100); easing.type: Easing.OutCubic }
            }
          }

          Touch {
            id: trackTouch
            anchors.topMargin: -Style.space(5)
            anchors.bottomMargin: -Style.space(5)
            stop: "size"
            preventStealing: true

            function take(x) {
              var px = Math.round(Reader.SMALLEST_FONT + Reader.clamp(x / width, 0, 1) * track.span)
              if (menu.service && px !== menu.fontPx) menu.service.setFontPx(px)
            }

            onPressed: function(mouse) { take(mouse.x) }
            onPositionChanged: function(mouse) { if (pressed) take(mouse.x) }
          }
        }
      }

      Setting {
        stop: "paged"
        name: "Layout"

        Row {
          id: layouts
          width: parent.width
          spacing: Style.space(6)

          Repeater {
            model: ["Scrolling", "Pages"]

            Pill {
              required property string modelData
              required property int index

              width: (layouts.width - layouts.spacing) / 2
              text: modelData
              stop: "paged"
              current: menu.service !== null && menu.service.paged === (index === 1)
              onClicked: menu.service.setSetting("paged", index === 1)
            }
          }
        }
      }

      Setting {
        stop: "look"
        name: "Colours"

        Row {
          id: looks
          width: parent.width
          spacing: Style.space(6)

          Repeater {
            model: Reader.LOOKS

            Pill {
              required property string modelData

              width: (looks.width - looks.spacing * (Reader.LOOKS.length - 1)) / Reader.LOOKS.length
              text: Reader.lookName(modelData)
              stop: "look"
              current: menu.service !== null && menu.service.look === modelData
              onClicked: menu.service.setSetting("look", modelData)
            }
          }
        }
      }

      Rule { visible: menu.overLibrary }

      Setting {
        stop: "folder"
        name: "Book folder"
        visible: menu.overLibrary

        Rectangle {
          width: parent.width
          height: Style.space(32)
          radius: Style.cornerRadius
          color: menu.well
          border.width: menu.line
          border.color: menu.editingFolder || folderTouch.containsMouse ? menu.accent : menu.rule

          Label {
            visible: !menu.editingFolder
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.margins: Style.space(10)
            anchors.verticalCenter: parent.verticalCenter
            text: menu.folderShown
            elide: Text.ElideMiddle
          }

          Touch {
            id: folderTouch
            visible: !menu.editingFolder
            stop: "folder"
            cursorShape: Qt.IBeamCursor
            onClicked: menu.beginFolderEdit()
          }

          TextField {
            id: pathField
            anchors.fill: parent
            visible: menu.editingFolder
            enabled: visible
            background: Item {}
            placeholderText: "Empty: the usual folders"
            placeholderTextColor: menu.dim
            foreground: menu.fg
            accent: menu.accent
            selectionTint: Util.mix(menu.well, menu.accent, 0.35)
            font.family: menu.fontFamily
            font.pixelSize: Style.font.body
            // Where the line of text stood, so that nothing jumps.
            leftPadding: Style.space(10)
            rightPadding: Style.space(10)
            verticalPadding: 0

            // Accept the keys this field handles. A Return left unaccepted
            // reaches the panel after the edit has closed and opens it again.
            Keys.onPressed: function(event) {
              if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) menu.commitFolder()
              else if (event.key === Qt.Key_Escape) menu.cancelFolder()
              else if (event.key === Qt.Key_Up || event.key === Qt.Key_Down) {
                menu.cancelFolder()
                menu.moveCursor(event.key === Qt.Key_Down ? 1 : -1)
              } else if (event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab) menu.cancelFolder()
              else {
                event.accepted = false
                return
              }
              event.accepted = true
            }
          }
        }
      }

      Way {
        stop: "open"
        visible: menu.overLibrary
        text: "Open in the file manager"
        mark: String.fromCodePoint(0xF0770)
      }

      Rule { visible: menu.overLibrary }

      Label {
        visible: menu.overLibrary
        leftPadding: menu.inset
        topPadding: Style.space(7)
        bottomPadding: Style.space(5)
        text: "Free books"
        font.bold: true
      }

      Repeater {
        model: Reader.FREE_LIBRARIES

        Way {
          required property var modelData
          required property int index

          visible: menu.overLibrary
          stop: "site" + index
          text: modelData.name
          note: modelData.note
          mark: String.fromCodePoint(0xF03CC)
        }
      }

      Rule {}

      Way {
        stop: "keys"
        text: "Keyboard shortcuts"
        mark: "?"
      }
    }
  }
}
