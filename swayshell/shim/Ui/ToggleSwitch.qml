import QtQuick
import qs.core

Rectangle {
  id: root

  property bool checked: false
  property bool busy: false
  property bool hasCursor: false

  signal toggled()

  implicitHeight: Theme.labelFontSize + Math.round(Theme.spacing * 0.75)
  implicitWidth: implicitHeight * 2
  radius: height / 2
  opacity: enabled && !busy ? 1 : Theme.disabledControlOpacity
  color: checked ? Theme.accent : Theme.surface
  border.width: Theme.borderWidth
  border.color: checked || hasCursor || activeFocus ? Theme.accent : Theme.muted

  Accessible.role: Accessible.CheckBox
  Accessible.checkable: true
  Accessible.checked: checked
  Accessible.onPressAction: if (root.enabled && !root.busy) root.toggled()

  Rectangle {
    readonly property real inset: Math.max(2, Math.round(root.height / 6))
    x: root.checked ? parent.width - width - inset : inset
    anchors.verticalCenter: parent.verticalCenter
    height: parent.height - 2 * inset
    width: height
    radius: height / 2
    color: root.checked ? Theme.accentText : Theme.muted
  }

  HoverHandler {
    enabled: root.enabled && !root.busy
    cursorShape: Qt.PointingHandCursor
  }

  TapHandler {
    enabled: root.enabled && !root.busy
    onTapped: root.toggled()
  }
}
