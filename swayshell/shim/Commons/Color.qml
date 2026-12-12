pragma Singleton
import QtQuick
import qs.core

QtObject {
  readonly property color foreground: Theme.text
  readonly property color muted: Theme.muted
  readonly property color urgent: Theme.critical
  readonly property color accent: Theme.accent
  readonly property color accentForeground: Theme.accentText
  readonly property color background: Theme.base
  readonly property color surface: Theme.surface
  readonly property color warning: Theme.warning
  readonly property color clear: Theme.clear
}
