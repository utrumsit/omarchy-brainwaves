import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Beats.js" as Beats

// Bar face of binaural beats. The engine lives in Service.qml
// (one per shell); this widget is one per monitor and only renders + relays.
//
//   left click    popup with the eight presets and bed controls
//   right click   master mute / restore (tones + noise + rain)
//   in popup      arrows move focus; Enter/Space activates; "?" (or the
//                 header ? button) swaps the grid for a gesture cheat
//                 sheet; Esc closes the sheet first, then the popup
BarWidget {
  id: root
  moduleName: "utrumsit.brainwaves"

  readonly property var beats: bar && bar.shell && typeof bar.shell.serviceFor === "function"
    ? bar.shell.serviceFor("utrumsit.brainwaves") : null
  readonly property bool ready: beats !== null && beats !== undefined
  readonly property bool playing: ready ? beats.playing : false
  readonly property bool noise: ready ? beats.noise : Beats.DEFAULT_NOISE
  readonly property bool rain: ready ? beats.rain : false
  readonly property bool noiseLive: ready ? beats.noiseLive : false
  readonly property bool rainLive: ready ? beats.rainLive : false
  readonly property bool sounding: ready ? beats.sounding : false
  readonly property bool muted: ready ? beats.muted : false
  readonly property real volume: ready ? beats.volume : 1
  readonly property real noiseVolume: ready ? beats.noiseVolume : 1
  readonly property real rainVolume: ready ? beats.rainVolume : 1
  readonly property real carrierHz: ready ? beats.carrierHz : Beats.DEFAULT_CARRIER
  readonly property real carrierLevel: Beats.levelFromCarrier(carrierHz)
  readonly property string noiseColor: ready ? beats.noiseColor : Beats.DEFAULT_NOISE_COLOR
  readonly property real maskFreq: ready ? beats.maskFreq : Beats.DEFAULT_MASK_FREQ
  readonly property real beatHz: ready ? beats.beatHz : 10
  readonly property string presetName: ready ? beats.presetName : "Brainwaves"
  readonly property string effect: ready ? beats.effect : ""
  readonly property string beatText: ready ? beats.beatText : ""
  readonly property string toneMode: ready ? beats.toneMode : "binaural"
  readonly property var presets: ready ? beats.presets : Beats.PRESETS
  readonly property string presetId: ready ? beats.presetId : Beats.DEFAULT_PRESET
  readonly property var leftPresets: Beats.column(presets, 0)
  readonly property var rightPresets: Beats.column(presets, 1)

  readonly property color accent: Commons.Color.accent
  readonly property color fg: bar ? bar.foreground : Commons.Color.foreground
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family
  readonly property color iconColor: root.sounding ? root.accent : (root.bar ? root.bar.barForeground : Commons.Color.foreground)

  readonly property string tooltip: {
    if (!root.ready) return "Brainwaves"
    if (root.playing)
      return root.presetName + " · " + root.effect + " · " + root.beatText
             + (root.noiseLive ? " · noise" : "")
             + (root.rainLive ? " · rain" : "")
    if (root.muted) return "Brainwaves — muted, right-click to restore"
    if (root.sounding) return "Brainwaves — right-click to mute all"
    return "Brainwaves — click for presets (arrows + Enter in popup); right-click mutes/restores all"
  }

  property bool popupOpen: false
  // True while the popup shows the gesture cheat sheet in place of the
  // preset grid ("?" button / "?" key). Reset on every open and close.
  property bool helpOpen: false
  // True while the cheat sheet's reset button shows its "Defaults restored"
  // confirmation (~1.2 s). Never survives an open/close cycle of the sheet.
  property bool resetFlash: false
  onHelpOpenChanged: resetFlash = false

  // Keyboard cursor. Header row (-1): carrier | volume | noise | rain.
  // Preset rows 0–3: 2-column grid. Focus rings only while keyboardNavActive.
  // Shift+Up/Down nudges the focused header control (Hz / %).
  property int cursorRow: 0
  property int cursorCol: 0
  property bool keyboardNavActive: false
  // True briefly while Shift-nudging so icons match drag scrub visuals.
  property bool nudgeFlash: false
  // True briefly while Shift-wheel adjusts the mask/notch frequency, so the
  // noise caption can show the frequency instead of the color name.
  property bool maskAdjustFlash: false

  // Noise caption: the active color name; while Shift-adjusting a
  // mask/notch bed it shows the frequency instead (e.g. "6k").
  readonly property string noiseCaption: {
    if (root.maskAdjustFlash && (root.noiseColor === "mask" || root.noiseColor === "notch")) {
      var k = Math.round(root.maskFreq / 100) / 10
      return (k === Math.round(k) ? String(Math.round(k)) : String(k)) + "k"
    }
    return root.noiseColor
  }

  readonly property int headerCols: 4
  readonly property int presetCols: 2
  readonly property int presetMaxRow: Math.max(0, Math.ceil(presets.length / presetCols) - 1)
  readonly property real volumeStep: 0.01
  readonly property real carrierStep: 1
  readonly property int headerIconH: Style.space(44)
  readonly property int headerValueH: Style.font.caption + Style.space(4)
  // Preset grid footprint. The help sheet reuses this exact box, so
  // swapping grid <-> cheat sheet cannot resize the popup. PresetTile's
  // height and the preset column gap live here so both stay in sync.
  readonly property int presetTileH: Style.space(76)
  readonly property int presetColGap: Style.space(8)
  readonly property int presetGridRows: presets.length > 0 ? presetMaxRow + 1 : 0
  readonly property int presetGridHeight: presetGridRows * presetTileH
    + Math.max(0, presetGridRows - 1) * presetColGap

  readonly property bool opened: popupOpen
  function open() {
    popupOpen = true
    helpOpen = false
    keyboardNavActive = false
    resetCursor()
  }
  function close() {
    popupOpen = false
    helpOpen = false
    keyboardNavActive = false
  }
  function togglePanel() {
    popupOpen = !popupOpen
    helpOpen = false
    if (popupOpen) {
      keyboardNavActive = false
      resetCursor()
    } else {
      keyboardNavActive = false
    }
  }
  // "?" button / "?" key: swap the preset grid for the gesture cheat
  // sheet in place (same footprint — the popup never resizes).
  function toggleHelp() {
    helpOpen = !helpOpen
  }
  // Esc: dismiss the cheat sheet first; only then the popup.
  function dismiss() {
    if (helpOpen) {
      helpOpen = false
      return
    }
    close()
  }

  function presetAt(row, col) {
    var list = root.presets
    if (!Array.isArray(list)) return null
    var i = row * 2 + col
    return (i >= 0 && i < list.length) ? list[i] : null
  }

  function resetCursor() {
    // Land on the playing preset when possible; otherwise Alpha.
    if (root.playing && root.presetId) {
      var list = root.presets
      for (var i = 0; i < list.length; i++) {
        if (list[i] && list[i].id === root.presetId) {
          cursorRow = Math.floor(i / 2)
          cursorCol = i % 2
          return
        }
      }
    }
    cursorRow = 1
    cursorCol = 0
  }

  function focusPreset(id) {
    keyboardNavActive = false
    var list = root.presets
    if (!Array.isArray(list)) return
    for (var i = 0; i < list.length; i++) {
      if (list[i] && list[i].id === id) {
        cursorRow = Math.floor(i / 2)
        cursorCol = i % 2
        return
      }
    }
  }

  function focusBed(which) {
    keyboardNavActive = false
    cursorRow = -1
    cursorCol = (String(which) === "rain") ? 3 : 2
  }

  function focusHeader(which) {
    keyboardNavActive = false
    cursorRow = -1
    var w = String(which || "")
    if (w === "carrier") cursorCol = 0
    else if (w === "volume") cursorCol = 1
    else if (w === "rain") cursorCol = 3
    else cursorCol = 2
  }

  function headerColMax() { return root.headerCols - 1 }

  function moveCursor(dx, dy) {
    keyboardNavActive = true
    var row = cursorRow
    var col = cursorCol

    if (row < 0) {
      // Header strip.
      if (dy > 0) {
        // Down into presets: carrier/volume → left col, noise/rain → right.
        cursorRow = 0
        cursorCol = col >= 2 ? 1 : 0
        return
      }
      if (dy < 0)
        return
      col = col + dx
      if (col < 0) col = 0
      if (col > headerColMax()) col = headerColMax()
      cursorCol = col
      return
    }

    // Preset grid.
    if (dy < 0 && row === 0) {
      cursorRow = -1
      // Left preset col → carrier; right → noise (skip volume unless coming from right via left).
      cursorCol = col === 0 ? 0 : 2
      return
    }

    row = row + dy
    col = col + dx
    if (row < 0) row = 0
    if (row > presetMaxRow) row = presetMaxRow
    if (col < 0) col = 0
    if (col > 1) col = 1
    cursorRow = row
    cursorCol = col
  }

  function cursorOnCarrier() { return cursorRow < 0 && cursorCol === 0 }
  function cursorOnVolume() { return cursorRow < 0 && cursorCol === 1 }
  function cursorOnNoise() { return cursorRow < 0 && cursorCol === 2 }
  function cursorOnRain() { return cursorRow < 0 && cursorCol === 3 }
  function cursorOnPreset(id) {
    if (cursorRow < 0) return false
    var p = presetAt(cursorRow, cursorCol)
    return !!(p && p.id === id)
  }

  function nudgeFocused(dir) {
    if (!root.ready) return
    keyboardNavActive = true
    nudgeFlash = true
    nudgeFlashTimer.restart()
    var d = dir >= 0 ? 1 : -1
    if (cursorRow >= 0) return
    if (cursorOnCarrier()) {
      root.beats.setCarrier(root.carrierHz + d * root.carrierStep)
      return
    }
    if (cursorOnVolume()) {
      root.beats.setVolume(Math.max(0, Math.min(1, root.volume + d * root.volumeStep)))
      return
    }
    if (cursorOnNoise()) {
      root.beats.setNoiseVolume(Math.max(0, Math.min(1, root.noiseVolume + d * root.volumeStep)))
      return
    }
    if (cursorOnRain()) {
      root.beats.setRainVolume(Math.max(0, Math.min(1, root.rainVolume + d * root.volumeStep)))
    }
  }

  function activateCursor() {
    if (!root.ready) return
    keyboardNavActive = true
    if (cursorRow < 0) {
      // Header: Space is on/off only — levels move via drag / Shift+Up/Down.
      if (cursorOnCarrier()) { root.beats.toggleTones(); return }
      if (cursorOnVolume()) { root.beats.toggleTones(); return }
      if (cursorOnNoise()) { root.beats.toggleNoise(); return }
      if (cursorOnRain()) { root.beats.toggleRain(); return }
      return
    }
    var p = presetAt(cursorRow, cursorCol)
    if (p && p.id) root.beats.play(p.id)
  }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  Timer {
    id: nudgeFlashTimer
    interval: 120
    onTriggered: root.nudgeFlash = false
  }

  Timer {
    id: maskFlashTimer
    interval: 1200
    onTriggered: root.maskAdjustFlash = false
  }

  Timer {
    id: resetFlashTimer
    interval: 1200
    repeat: false
    onTriggered: root.resetFlash = false
  }

  IpcHandler {
    target: "utrumsit.brainwaves"
    function open(): void { root.open() }
    function close(): void { root.close() }
    function toggle(): void { root.togglePanel() }
    function show(): void { root.open() }
    function hide(): void { root.close() }
  }

  component PresetTile: BorderSurface {
    id: tile
    property var preset: ({})
    readonly property bool selected: root.playing && preset && preset.id === root.presetId
    readonly property bool hot: tileMouse.containsMouse
    readonly property bool hasCursor: root.keyboardNavActive && preset && root.cursorOnPreset(preset.id)
    // Theme selected-border-width defaults to 0; force a 1px box so the
    // grid seams stay visible (and so a selected fill edge cannot stand
    // in for a neighbor's missing left border).
    readonly property var tileBorderSpec: {
      // Focus ring must win over selected fill — otherwise the playing preset
      // looks unfocused while the keyboard is parked on it.
      var state = hasCursor ? "focus" : (selected ? "selected" : (hot ? "hover-cursor" : "normal"))
      var spec = Border.controlSpec(state, root.fg, root.accent)
      var w = Math.max(Border.left(spec), Border.right(spec), Border.top(spec), Border.bottom(spec), Border.uniformWidth(spec))
      if (w <= 0)
        return Border.withWidth(spec, Math.max(1, Style.normalBorderWidth))
      return spec
    }

    implicitHeight: root.presetTileH
    radius: Style.cornerRadius
    // Do not clip — BorderOverlay AA sits on the edge and clip eats it.
    color: hasCursor
      ? Style.focusFillFor(root.fg, root.accent)
      : (selected
        ? Style.selectedFillFor(root.fg, root.accent)
        : Style.controlFill(false, hot, root.fg, root.accent))
    borderSpec: tileBorderSpec

    Behavior on color { ColorAnimation { duration: 100 } }

    Row {
      anchors.fill: parent
      anchors.leftMargin: Style.spacing.rowPaddingX
      anchors.rightMargin: Style.spacing.rowPaddingX
      anchors.topMargin: Style.space(10)
      anchors.bottomMargin: Style.space(10)
      spacing: Style.space(8)

      Column {
        anchors.verticalCenter: parent.verticalCenter
        spacing: Style.space(2)

        Text {
          textFormat: Text.PlainText
          text: tile.preset && tile.preset.name ? tile.preset.name : ""
          color: tile.selected ? root.accent : root.fg
          font.family: root.fontFamily
          font.pixelSize: Style.font.subtitle
          font.bold: true
          wrapMode: Text.NoWrap
        }

        Text {
          textFormat: Text.PlainText
          text: tile.preset && tile.preset.effect ? tile.preset.effect : ""
          color: tile.selected ? root.accent : Qt.darker(root.fg, 1.5)
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          wrapMode: Text.NoWrap
        }

        Text {
          textFormat: Text.PlainText
          text: tile.preset ? Beats.beatLabel(tile.preset.beat) : ""
          color: tile.selected ? root.accent : Qt.darker(root.fg, 1.35)
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          font.bold: true
          font.letterSpacing: 0.6
          wrapMode: Text.NoWrap
        }
      }

      Item {
        width: Math.max(1, parent.width - parent.children[0].width - parent.spacing)
        height: parent.height

        Oscilloscope {
          anchors.centerIn: parent
          width: Math.min(parent.width, parent.height * 2.4)
          height: Math.min(parent.height * 0.78, parent.width * 0.5)
          hz: tile.preset && tile.preset.beat ? tile.preset.beat : 10
          color: root.accent
          active: tile.selected
        }
      }
    }

    MouseArea {
      id: tileMouse
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onClicked: {
        if (!root.ready || !tile.preset || !tile.preset.id) return
        root.focusPreset(tile.preset.id)
        root.beats.play(tile.preset.id)
      }
    }
  }

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: ""
    labelVisible: false
    hasVisualContent: true
    keepSpace: true
    foreground: root.iconColor
    dimmed: false
    useActiveColor: false
    tooltipText: root.tooltip
    horizontalMargin: 8.75
    verticalPadding: 8.75
    // Name only when playing with the popup closed — keeps the chip compact
    // while the popup is open so toggling presets cannot slide the anchor.
    fixedWidth: {
      if (root.vertical) return -1
      if (root.playing && !root.popupOpen) {
        return Math.ceil(
          Style.bar.iconCanvas + Style.space(6) + longestPresetLabel.implicitWidth
          + Style.spaceReal(8.75) * 2
        )
      }
      return Style.bar.iconSlot
    }
    fixedHeight: root.vertical ? Style.bar.iconSlot : -1

    Text {
      id: longestPresetLabel
      visible: false
      textFormat: Text.PlainText
      text: {
        var best = "Gamma"
        var list = root.presets
        for (var i = 0; i < list.length; i++) {
          var n = list[i] && list[i].name ? String(list[i].name) : ""
          if (n.length > best.length) best = n
        }
        return best
      }
      font.family: button.fontFamily
      font.pixelSize: button.fontSize
    }

    onPressed: function(b) {
      if (!root.ready) return
      if (b === Qt.MiddleButton) return
      if (b === Qt.RightButton) root.beats.toggle()
      else root.togglePanel()
    }

    Row {
      id: contentRow
      anchors.centerIn: parent
      spacing: Style.space(6)

      SineIcon {
        iconSize: Style.bar.iconCanvas
        color: root.iconColor
        restLevel: Beats.levelFromCarrier(Beats.DEFAULT_CARRIER)
        anchors.verticalCenter: parent.verticalCenter
      }

      Text {
        visible: root.playing && !root.popupOpen && !root.vertical
        textFormat: Text.PlainText
        text: root.presetName
        color: root.iconColor
        font.family: button.fontFamily
        font.pixelSize: button.fontSize
        width: longestPresetLabel.implicitWidth
        elide: Text.ElideNone
        anchors.verticalCenter: parent.verticalCenter
      }
    }
  }

  KeyboardPanel {
    id: popup
    anchorItem: root
    bar: root.bar
    owner: root
    open: root.popupOpen
    focusTarget: keyCatcher
    contentWidth: popup.fittedContentWidth(Style.space(456))
    contentHeight: popup.fittedContentHeight(column.implicitHeight)

    BinauralKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      onCloseRequested: root.dismiss()
      onMoveRequested: function(dx, dy) { root.moveCursor(dx, dy) }
      onNudgeRequested: function(dir) { root.nudgeFocused(dir) }
      onActivateRequested: root.activateCursor()
      // "?" anywhere in the popup toggles the gesture cheat sheet.
      onTextKey: function(t) { if (t === "?") root.toggleHelp() }

    Column {
      id: column
      width: parent.width
      spacing: Style.space(12)

      Item {
        id: headerRow
        width: parent.width
        height: root.headerIconH + root.headerValueH

        Item {
          id: heroIcon
          anchors.left: parent.left
          anchors.top: parent.top
          // Width follows the icon only — Hz text uses a fixed slot
          // (sized for the widest label, 500 Hz) so carrier digits
          // cannot shove amplitude / beds sideways.
          width: heroSine.width
          height: root.headerIconH + root.headerValueH

          BorderSurface {
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.top: parent.top
            anchors.topMargin: Math.max(0, Math.round((root.headerIconH - heroSine.height - Style.space(10)) / 2))
            width: Math.ceil(heroSine.width + Style.space(10))
            height: Math.ceil(heroSine.height + Style.space(10))
            radius: Math.min(Style.cornerRadius, Math.floor(height / 2))
            color: root.keyboardNavActive && root.cursorOnCarrier()
              ? Style.focusFillFor(root.fg, root.accent) : "transparent"
            borderSpec: root.keyboardNavActive && root.cursorOnCarrier()
              ? Border.controlSpec("focus", root.fg, root.accent)
              : Border.controlSpec("normal", root.fg, root.accent)
            opacity: root.keyboardNavActive && root.cursorOnCarrier() ? 1 : 0
            z: 0
            Behavior on opacity { NumberAnimation { duration: 100 } }
          }

          SineIcon {
            id: heroSine
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.top: parent.top
            anchors.topMargin: Math.max(0, Math.round((root.headerIconH - height) / 2))
            z: 1
            iconSize: Style.font.display
            // Grey when tones off — focus ring stays separate.
            color: root.playing ? root.accent : root.fg
            level: root.carrierLevel
            restLevel: Beats.levelFromCarrier(Beats.DEFAULT_CARRIER)
            scrubbing: carrierScrub.valueScrubbing
              || (root.nudgeFlash && root.keyboardNavActive && root.cursorOnCarrier())
          }

          // Metrics for the widest Hz label in-band (500 Hz).
          Text {
            id: carrierHzMetrics
            visible: false
            textFormat: Text.PlainText
            text: "500 Hz"
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            font.bold: true
          }

          Text {
            id: carrierValue
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.top: parent.top
            anchors.topMargin: root.headerIconH
            width: carrierHzMetrics.implicitWidth
            horizontalAlignment: Text.AlignHCenter
            textFormat: Text.PlainText
            text: Math.round(root.carrierHz) + " Hz"
            color: root.playing ? root.accent : root.fg
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            font.bold: true
            opacity: carrierScrub.valueScrubbing || carrierScrub.containsMouse
              || (root.keyboardNavActive && root.cursorOnCarrier()) ? 1 : 0
            z: 2
            Behavior on opacity { NumberAnimation { duration: 120; easing.type: Easing.OutCubic } }
          }

          VertScrub {
            id: carrierScrub
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.top: parent.top
            width: Math.max(heroSine.width, Style.space(44))
            height: root.headerIconH
            value: root.carrierLevel
            resetGestures: true
            onScrubbed: function(v) {
              root.focusHeader("carrier")
              if (root.ready) root.beats.setCarrier(Beats.carrierFromLevel(v))
            }
            // Tap / Space: tones on/off (not a value change).
            onTapped: {
              root.focusHeader("carrier")
              if (root.ready) root.beats.toggleTones()
            }
            // Double-click or right-click → default carrier (200 Hz).
            onResetRequested: {
              root.focusHeader("carrier")
              if (root.ready) root.beats.setCarrier(Beats.DEFAULT_CARRIER)
            }
          }
        }

        Column {
          id: heroCopy
          anchors.left: heroIcon.right
          anchors.leftMargin: Style.space(14)
          anchors.top: parent.top
          anchors.topMargin: Math.max(0, Math.round((root.headerIconH - height) / 2))
          spacing: Style.space(2)
          width: Math.max(titleLine.width, heroMeta.implicitWidth)

          Item {
            id: titleLine
            readonly property int hzPadX: Style.space(5)
            readonly property int hzPadY: Style.space(3)
            readonly property int rawPillY: Math.round(heroTitle.baselineOffset - hzLabel.baselineOffset - hzPadY)
            readonly property int lift: Math.max(0, -rawPillY)
            width: heroTitle.implicitWidth + (hzPill.visible ? Style.space(8) + hzPill.width : 0)
            height: {
              var h = lift + heroTitle.implicitHeight
              if (hzPill.visible)
                h = Math.max(h, lift + rawPillY + hzPill.height)
              return h
            }

            Text {
              id: heroTitle
              x: 0
              y: titleLine.lift
              textFormat: Text.PlainText
              text: root.playing ? root.presetName : "Brainwaves"
              color: root.fg
              font.family: root.fontFamily
              font.pixelSize: Style.font.title
              font.bold: true
            }

            BorderSurface {
              id: hzPill
              visible: root.playing
              x: heroTitle.x + heroTitle.implicitWidth + Style.space(8)
              y: titleLine.lift + titleLine.rawPillY
              width: hzLabel.implicitWidth + titleLine.hzPadX * 2
              height: hzLabel.implicitHeight + titleLine.hzPadY * 2
              color: "transparent"
              borderSpec: Border.controlSpec("normal", root.fg, root.accent)
              radius: Math.min(Style.cornerRadius, Math.floor(height / 2))

              Text {
                id: hzLabel
                x: titleLine.hzPadX
                y: titleLine.hzPadY
                textFormat: Text.PlainText
                // Isochronic mode gets a small marker; binaural shows just
                // the rate. Focus/breathe presets show their rate as usual.
                text: root.beatText + (root.toneMode === "isochronic" ? " · iso" : "")
                color: Qt.darker(root.fg, 1.4)
                font.family: root.fontFamily
                font.pixelSize: Style.font.body
                font.bold: true
              }

              // Click the pill to toggle binaural/isochronic rendering.
              MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: if (root.ready) root.beats.toggleMode()
              }
            }
          }

          Text {
            id: heroMeta
            textFormat: Text.PlainText
            // Idle: binaural needs headphones; isochronic works on speakers.
            text: (root.playing
              ? root.effect
              : (root.toneMode === "isochronic" ? "Speakers OK" : "Headphones")
            ).toUpperCase()
            color: Qt.darker(root.fg, 1.4)
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            font.bold: true
            font.letterSpacing: 1.2
            wrapMode: Text.NoWrap
          }
        }

        VolumeScope {
          id: volScope
          anchors.left: heroCopy.right
          anchors.leftMargin: Style.space(10)
          anchors.right: floorControls.left
          anchors.rightMargin: Style.space(4)
          anchors.top: parent.top
          iconBand: root.headerIconH
          valueBand: root.headerValueH
          volume: root.volume
          hasCursor: root.keyboardNavActive && root.cursorOnVolume()
          nudging: root.nudgeFlash && root.keyboardNavActive && root.cursorOnVolume()
          // Wave runs only while a preset is actually playing — beds alone
          // must not look like a selected beat.
          active: root.playing
          hz: root.playing ? root.beatHz : 10
          color: root.accent
          idleColor: root.fg
          fontFamily: root.fontFamily
          onMoved: function(v) {
            root.focusHeader("volume")
            if (root.ready) root.beats.setVolume(v)
          }
          onActivated: {
            root.focusHeader("volume")
            if (root.ready) root.beats.toggleTones()
          }
        }

        Row {
          id: floorControls
          anchors.right: parent.right
          anchors.rightMargin: Style.space(4)
          anchors.top: parent.top
          spacing: Style.space(7)

          // Compact "?" help toggle in the header's spare slot, just left
          // of the beds. Click (or the "?" key) swaps the preset grid for
          // the gesture cheat sheet in place — the flexing volume scope
          // absorbs the width, so nothing else moves and the popup never
          // grows.
          Item {
            id: helpToggle
            width: Math.ceil(helpGlyph.implicitWidth) + Style.space(6)
            height: root.headerIconH + root.headerValueH

            Text {
              id: helpGlyph
              anchors.horizontalCenter: parent.horizontalCenter
              anchors.top: parent.top
              // Centered on the icon band, like the bed glyphs.
              anchors.topMargin: Math.max(0, Math.round((root.headerIconH - height) / 2))
              textFormat: Text.PlainText
              text: "?"
              // Dim at rest; brighter on hover, accent while the sheet is up.
              color: root.helpOpen ? root.accent
                : (helpToggleMouse.containsMouse ? root.fg : Qt.darker(root.fg, 1.4))
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              font.bold: true
              Behavior on color { ColorAnimation { duration: 100 } }
            }

            MouseArea {
              id: helpToggleMouse
              anchors.fill: parent
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onClicked: root.toggleHelp()
            }

            PanelToolTip {
              visible: helpToggleMouse.containsMouse
              text: "Gestures & keys"
              fontFamily: root.fontFamily
            }
          }

          FloorButton {
            on: root.noiseLive
            hasCursor: root.keyboardNavActive && root.cursorOnNoise()
            bed: "noise"
            tip: "Noise"
            volume: root.noiseVolume
            glyph: noiseGlyph
            caption: root.noiseCaption
            captionVisible: true
            wheelCycles: true
            rightCycles: true
            onActivated: {
              root.focusBed("noise")
              if (root.ready) root.beats.toggleNoise()
            }
            onVolumeMoved: function(v) {
              root.focusBed("noise")
              if (root.ready) root.beats.setNoiseVolume(v)
            }
            // Wheel cycles colors (up = next, down = prev) instead of
            // changing volume; Shift+wheel nudges the mask frequency when
            // the color is mask or notch. Right-click cycles to next and
            // never triggers the tap toggle.
            onWheeled: function(dir, shift) {
              if (shift && (root.noiseColor === "mask" || root.noiseColor === "notch")) {
                if (root.ready) root.beats.nudgeMaskFreq(dir)
                root.maskAdjustFlash = true
                maskFlashTimer.restart()
              } else {
                if (root.ready) root.beats.cycleNoiseColor(dir)
              }
            }
            onRightTapped: if (root.ready) root.beats.cycleNoiseColor(1)
          }
          FloorButton {
            on: root.rainLive
            hasCursor: root.keyboardNavActive && root.cursorOnRain()
            bed: "rain"
            tip: "Rain"
            volume: root.rainVolume
            glyph: rainGlyph
            onActivated: {
              root.focusBed("rain")
              if (root.ready) root.beats.toggleRain()
            }
            onVolumeMoved: function(v) {
              root.focusBed("rain")
              if (root.ready) root.beats.setRainVolume(v)
            }
          }
        }
      }

      // Grid and cheat sheet share one fixed box (root.presetGridHeight),
      // so swapping between them cannot resize the popup. height and
      // implicitHeight are both pinned so the enclosing Column measures the
      // same footprint whether the grid or the sheet is the visible child.
      Item {
        id: bodyArea
        width: parent.width
        height: root.presetGridHeight
        implicitHeight: root.presetGridHeight

        Row {
          // Floor column widths so an odd leftover pixel cannot overlap the
          // neighbor. A 1px overlap lets the selected fill cover the right
          // column's left border (visible when a left-column preset is on).
          id: presetRow
          visible: !root.helpOpen
          width: parent.width
          height: parent.height
          spacing: Style.space(10)
          readonly property int colWidth: Math.max(1, Math.floor((width - spacing) / 2))

          Column {
            width: presetRow.colWidth
            spacing: root.presetColGap

            Repeater {
              model: root.leftPresets
              PresetTile {
                required property var modelData
                width: parent.width
                preset: modelData
              }
            }
          }

          Column {
            width: presetRow.colWidth
            spacing: root.presetColGap

            Repeater {
              model: root.rightPresets
              PresetTile {
                required property var modelData
                width: parent.width
                preset: modelData
              }
            }
          }
        }

        // Gesture cheat sheet — same width and height as the grid above,
        // swapped in with visible: so the footprint never changes.
        Item {
          id: helpSheet
          visible: root.helpOpen
          width: parent.width
          height: parent.height

          // Widest label ("Bar icon") sets the shared label column, so
          // every description starts at the same x.
          Text {
            id: helpLabelMetrics
            visible: false
            textFormat: Text.PlainText
            text: "Bar icon"
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            font.bold: true
          }

          // Gesture rows live in everything above the reset button, so the
          // two can never overlap however the theme scales fonts and spacing.
          Item {
            id: helpEntriesArea
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.bottom: resetDefaultsRow.top
            anchors.bottomMargin: Style.space(8)

            Column {
              anchors.verticalCenter: parent.verticalCenter
              width: parent.width
              spacing: Style.space(10)

              HelpEntry {
                width: parent.width
                labelWidth: helpLabelMetrics.implicitWidth
                label: "Sine"
                desc1: "drag carrier 60–500 Hz · right/double-click resets 200"
              }

              HelpEntry {
                width: parent.width
                labelWidth: helpLabelMetrics.implicitWidth
                label: "Hz pill"
                desc1: "click switches binaural/isochronic"
              }

              HelpEntry {
                width: parent.width
                labelWidth: helpLabelMetrics.implicitWidth
                label: "Scope"
                desc1: "click mute/unmute · drag for tone volume"
              }

              HelpEntry {
                width: parent.width
                labelWidth: helpLabelMetrics.implicitWidth
                label: "Noise"
                desc1: "click on/off · drag volume · scroll or right-click color"
                desc2: "Shift+scroll sets mask/notch Hz"
              }

              HelpEntry {
                width: parent.width
                labelWidth: helpLabelMetrics.implicitWidth
                label: "Rain"
                desc1: "click on/off · drag or scroll volume"
              }

              HelpEntry {
                width: parent.width
                labelWidth: helpLabelMetrics.implicitWidth
                label: "Bar icon"
                desc1: "right-click mutes/restores all"
              }

              HelpEntry {
                width: parent.width
                labelWidth: helpLabelMetrics.implicitWidth
                label: "Keys"
                desc1: "arrows/hjkl move · Enter/Space toggle"
                desc2: "Shift+Up/Down nudge · ? help"
              }
            }
          }

          // Compact "Reset defaults" panic button pinned to the bottom of
          // the sheet — the popup footprint never changes. Width is measured
          // from the longer confirmation label ("Defaults restored"), so the
          // button keeps a stable size while it confirms.
          Item {
            id: resetDefaultsRow
            anchors.bottom: parent.bottom
            anchors.horizontalCenter: parent.horizontalCenter
            width: resetLabelMetrics.implicitWidth + Style.space(24)
            height: Style.space(24)

            Text {
              id: resetLabelMetrics
              visible: false
              textFormat: Text.PlainText
              text: "Defaults restored"
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              font.bold: true
            }

            BorderSurface {
              anchors.fill: parent
              radius: Math.min(Style.cornerRadius, Math.floor(height / 2))
              color: Style.controlFill(false, resetDefaultsMouse.containsMouse,
                                      root.fg, root.accent)
              borderSpec: Border.controlSpec(
                resetDefaultsMouse.containsMouse ? "hover-cursor" : "normal",
                root.fg, root.accent)
              Behavior on color { ColorAnimation { duration: 100 } }
            }

            Text {
              anchors.centerIn: parent
              textFormat: Text.PlainText
              text: root.resetFlash ? "Defaults restored" : "Reset defaults"
              color: root.resetFlash ? root.accent : root.fg
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              font.bold: true
              Behavior on color { ColorAnimation { duration: 100 } }
            }

            MouseArea {
              id: resetDefaultsMouse
              anchors.fill: parent
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onClicked: {
                if (!root.ready || typeof root.beats.resetDefaults !== "function") return
                root.beats.resetDefaults()
                root.resetFlash = true
                resetFlashTimer.restart()
              }
            }
          }
        }
      }
    }
    }
  }

  component FloorButton: Item {
    id: floor
    property bool on: false
    property bool hasCursor: false
    property string tip: ""
    property string bed: ""
    property real volume: 1
    property Component glyph: null
    // Caption slot: empty = percent on hover (rain). Set + captionVisible
    // = always-visible text (noise color); hover appends the percent.
    property string caption: ""
    property bool captionVisible: false
    // Opt-in gesture relays passed through to the inner scrub.
    property bool wheelCycles: false
    property bool rightCycles: false
    signal activated()
    signal volumeMoved(real volume)
    signal wheeled(int dir, bool shift)
    signal rightTapped()

    implicitWidth: Math.max(
      glyphLoader.item ? Math.ceil(glyphLoader.item.width) : Style.font.display,
      captionMetrics.implicitWidth
    )
    implicitHeight: root.headerIconH + root.headerValueH

    readonly property bool hot: scrub.containsMouse || scrub.valueScrubbing
    readonly property bool showValue: hot || hasCursor || scrub.valueScrubbing
    // Grey only when off — level is independent (Shift/drag). Focus ring separate.
    readonly property color glyphColor: {
      if (!floor.on)
        return root.fg
      if (floor.hot)
        return Qt.lighter(root.accent, 1.18)
      return root.accent
    }

    BorderSurface {
      anchors.horizontalCenter: parent.horizontalCenter
      anchors.top: parent.top
      anchors.topMargin: Math.max(0, Math.round((root.headerIconH - height) / 2))
      width: Math.ceil((glyphLoader.item ? glyphLoader.item.width : Style.font.display) + Style.space(10))
      height: Math.ceil(Style.font.display + Style.space(10))
      radius: Math.min(Style.cornerRadius, Math.floor(height / 2))
      color: floor.hasCursor ? Style.focusFillFor(root.fg, root.accent) : "transparent"
      borderSpec: floor.hasCursor
        ? Border.controlSpec("focus", root.fg, root.accent)
        : Border.controlSpec("normal", root.fg, root.accent)
      opacity: floor.hasCursor ? 1 : 0
      z: 0
      Behavior on opacity { NumberAnimation { duration: 100 } }
    }

    Loader {
      id: glyphLoader
      anchors.horizontalCenter: parent.horizontalCenter
      anchors.top: parent.top
      anchors.topMargin: Math.max(0, Math.round((root.headerIconH - (item ? item.height : Style.font.display)) / 2))
      z: 1
      sourceComponent: floor.glyph
      onLoaded: {
        if (!item) return
        item.iconSize = Style.font.display
        item.color = Qt.binding(function() { return floor.glyphColor })
        if (item.level !== undefined)
          item.level = Qt.binding(function() { return floor.volume })
        if (item.scrubbing !== undefined)
          item.scrubbing = Qt.binding(function() {
            return scrub.valueScrubbing || (floor.hasCursor && root.nudgeFlash)
          })
      }
    }

    Text {
      id: captionMetrics
      visible: false
      textFormat: Text.PlainText
      // Widest caption the slot can ever show, so hover text cannot shift
      // the button (or its neighbor) sideways.
      text: floor.caption !== "" ? floor.caption + " 100%" : "100%"
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      font.bold: true
    }

    Text {
      id: valueLabel
      anchors.horizontalCenter: parent.horizontalCenter
      anchors.top: parent.top
      anchors.topMargin: root.headerIconH
      textFormat: Text.PlainText
      text: {
        var pct = Math.round(floor.volume * 100) + "%"
        if (floor.caption !== "")
          return floor.showValue ? floor.caption + " " + pct : floor.caption
        return pct
      }
      color: floor.glyphColor
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      font.bold: true
      opacity: floor.captionVisible || floor.showValue ? 1 : 0
      z: 2

      Behavior on opacity { NumberAnimation { duration: 120; easing.type: Easing.OutCubic } }
    }

    VertScrub {
      id: scrub
      anchors.horizontalCenter: parent.horizontalCenter
      anchors.top: parent.top
      width: parent.width
      height: root.headerIconH
      value: floor.volume
      wheelCycles: floor.wheelCycles
      rightCycles: floor.rightCycles
      onScrubbed: function(v) { floor.volumeMoved(v) }
      onWheeled: function(dir, shift) { floor.wheeled(dir, shift) }
      onRightTapped: floor.rightTapped()
      onDraggingChanged: {
        if (scrub.dragging && floor.bed)
          root.focusBed(floor.bed)
      }
      onTapped: floor.activated()
    }

    PanelToolTip {
      visible: scrub.containsMouse && !scrub.dragging
      text: floor.tip
      fontFamily: root.fontFamily
    }
  }

  // One cheat-sheet row: bold label + dim description (one or two short
  // lines). labelWidth is shared by every row so descriptions align.
  component HelpEntry: Row {
    id: entry
    property int labelWidth: 0
    property string label: ""
    property string desc1: ""
    property string desc2: ""
    spacing: Style.space(8)

    Text {
      width: entry.labelWidth
      textFormat: Text.PlainText
      text: entry.label
      color: root.fg
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      font.bold: true
      wrapMode: Text.NoWrap
    }

    Column {
      spacing: Style.space(2)
      width: Math.max(1, entry.width - entry.labelWidth - entry.spacing)

      Text {
        width: parent.width
        textFormat: Text.PlainText
        text: entry.desc1
        color: Qt.darker(root.fg, 1.4)
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        wrapMode: Text.NoWrap
        elide: Text.ElideRight
      }

      Text {
        width: parent.width
        // Empty second line collapses out of the column entirely.
        visible: entry.desc2 !== ""
        textFormat: Text.PlainText
        text: entry.desc2
        color: Qt.darker(root.fg, 1.4)
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        wrapMode: Text.NoWrap
        elide: Text.ElideRight
      }
    }
  }

  Component {
    id: noiseGlyph
    NoiseIcon { iconSize: Style.font.display }
  }

  Component {
    id: rainGlyph
    RainIcon { iconSize: Style.font.display }
  }
}
