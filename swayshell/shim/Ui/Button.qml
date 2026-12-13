import QtQuick
import qs.core
import "../Commons"

Rectangle {
  id: root

  property string text: ""
  property string tooltipText: ""
  property bool focusable: true
  property bool selected: false
  property bool bordered: false
  property color foreground: Theme.text
  property string fontFamily: Theme.fontFamily
  property real fontSize: Theme.bodyFontSize
  readonly property bool hot: enabled && hover.hovered

  signal clicked()

  implicitWidth: text !== ""
    ? Math.max(Style.spacing.controlHeight, caption.implicitWidth + 2 * Style.spacing.controlPaddingX)
    : Style.spacing.controlHeight
  implicitHeight: Style.spacing.controlHeight
  radius: Theme.radius
  opacity: enabled ? 1 : Theme.disabledControlOpacity
  color: selected
    ? Theme.accent
    : enabled && (hover.hovered || activeFocus)
      ? Theme.surface
      : bordered ? Style.hoverFillFor(Theme.text, Theme.accent) : Theme.clear
  border.width: bordered || activeFocus ? Theme.borderWidth : 0
  border.color: selected || activeFocus ? Theme.accent : Theme.muted
  activeFocusOnTab: enabled && focusable

  Accessible.role: Accessible.Button
  Accessible.name: Theme.plainText(tooltipText || text, 128)
  Accessible.onPressAction: if (root.enabled) root.clicked()

  Text {
    id: caption
    visible: root.text !== ""
    anchors.left: parent.left
    anchors.right: parent.right
    anchors.verticalCenter: parent.verticalCenter
    anchors.leftMargin: Style.spacing.controlPaddingX
    anchors.rightMargin: Style.spacing.controlPaddingX
    text: root.text
    textFormat: Text.PlainText
    horizontalAlignment: Text.AlignHCenter
    elide: Text.ElideRight
    color: root.selected ? Theme.accentText : root.foreground
    font.family: root.fontFamily
    font.pixelSize: root.fontSize
    font.bold: root.selected
  }

  HoverHandler {
    id: hover
    enabled: root.enabled
    cursorShape: Qt.PointingHandCursor
  }

  TapHandler {
    enabled: root.enabled
    onTapped: root.clicked()
  }

  Keys.onSpacePressed: if (root.enabled) root.clicked()
  Keys.onReturnPressed: if (root.enabled) root.clicked()
  Keys.onEnterPressed: if (root.enabled) root.clicked()
}
