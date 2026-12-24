pragma Singleton
import QtQuick

// Test stand-in for the Hyprland singleton. The kit's Style listens to it for
// a config reload; no compositor is here to announce one.
QtObject {
  signal rawEvent(var event)
}
