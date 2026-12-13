import QtQuick
import qs.core
import "../Commons"

Rectangle {
  id: root

  property alias text: input.text
  property string placeholderText: ""

  signal accepted()

  implicitWidth: Theme.fieldWidth
  implicitHeight: Style.spacing.controlHeight
  radius: Theme.radius
  color: Theme.surface
  opacity: enabled ? 1 : Theme.disabledControlOpacity
  border.width: Theme.borderWidth
  border.color: input.activeFocus ? Theme.accent : Theme.muted

  TextInput {
    id: input
    anchors.fill: parent
    anchors.leftMargin: Style.spacing.controlPaddingX
    anchors.rightMargin: Style.spacing.controlPaddingX
    verticalAlignment: TextInput.AlignVCenter
    clip: true
    enabled: root.enabled
    readOnly: !root.enabled
    selectByMouse: true
    color: Theme.text
    selectionColor: Theme.accent
    selectedTextColor: Theme.accentText
    font.family: Theme.fontFamily
    font.pixelSize: Theme.bodyFontSize
    Accessible.name: Theme.plainText(root.placeholderText, 64)
    onAccepted: root.accepted()

    Text {
      anchors.fill: parent
      verticalAlignment: Text.AlignVCenter
      visible: input.text === ""
      text: root.placeholderText
      textFormat: Text.PlainText
      elide: Text.ElideRight
      color: Theme.muted
      font: input.font
    }
  }

  TapHandler {
    enabled: root.enabled
    onTapped: input.forceActiveFocus()
  }
}
