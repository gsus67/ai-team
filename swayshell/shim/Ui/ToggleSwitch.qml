import QtQuick
import qs.core
import "../Commons"

Rectangle {
  id: root

  property bool checked: false
  property bool busy: false
  property bool hasCursor: false
  readonly property bool rounded: Style.cornerRadius > 0

  signal toggled()

  implicitHeight: Theme.labelFontSize + Style.spacing.md
  implicitWidth: implicitHeight * 2
  radius: rounded ? height / 2 : 0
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
    radius: root.rounded ? height / 2 : 0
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
