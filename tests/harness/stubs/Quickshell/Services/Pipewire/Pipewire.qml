pragma Singleton
import QtQuick

// Test stand-in for the Pipewire singleton. Omarchy's Commons module holds a
// microphone helper that names it, so the module does not load without it.
// There is no sound here.
QtObject {
  readonly property var defaultAudioSource: null
}
