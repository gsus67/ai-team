import QtQuick
import QtQuick.Layouts
import qs.core
import "../Commons"

RowLayout {
  id: root

  property string label: ""
  property int from: 0
  property int to: 100
  property int value: 0
  property int stepSize: 1

  signal modified(int value)

  spacing: Style.spacing.xxs
  opacity: enabled ? 1 : Theme.disabledControlOpacity

  function clamp(next: int): int {
    return Math.max(root.from, Math.min(root.to, next))
  }

  function apply(next: int): void {
    const clamped = root.clamp(next)
    if (clamped !== root.value) root.modified(clamped)
    input.text = String(root.value)
  }

  function commitText(): void {
    const parsed = parseInt(input.text, 10)
    if (!isNaN(parsed)) root.apply(parsed)
    else input.text = String(root.value)
  }

  onValueChanged: {
    if (!input.activeFocus || input.text !== String(root.value))
      input.text = String(root.value)
  }

  Text {
    visible: root.label !== ""
    Layout.fillWidth: true
    Layout.minimumWidth: 0
    text: root.label
    textFormat: Text.PlainText
    elide: Text.ElideRight
    color: Theme.text
    font.family: Theme.fontFamily
    font.pixelSize: Theme.bodyFontSize
  }

  Button {
    text: "−"
    bordered: true
    enabled: root.enabled && root.value > root.from
    onClicked: root.apply(root.value - root.stepSize)
  }

  Rectangle {
    Layout.preferredWidth: Style.space(58)
    implicitHeight: Style.spacing.controlHeight
    radius: Theme.radius
    color: Theme.surface
    border.width: Theme.borderWidth
    border.color: input.activeFocus ? Theme.accent : Theme.muted

    TextInput {
      id: input
      anchors.fill: parent
      anchors.leftMargin: Style.spacing.xxs
      anchors.rightMargin: Style.spacing.xxs
      horizontalAlignment: TextInput.AlignHCenter
      verticalAlignment: TextInput.AlignVCenter
      clip: true
      enabled: root.enabled
      readOnly: !root.enabled
      selectByMouse: true
      text: String(root.value)
      validator: IntValidator { bottom: root.from; top: root.to }
      color: Theme.text
      selectionColor: Theme.accent
      selectedTextColor: Theme.accentText
      font.family: Theme.fontFamily
      font.pixelSize: Theme.bodyFontSize
      onEditingFinished: root.commitText()
      onAccepted: root.commitText()
      Keys.onUpPressed: root.apply(root.value + root.stepSize)
      Keys.onDownPressed: root.apply(root.value - root.stepSize)
    }

    TapHandler {
      enabled: root.enabled
      onTapped: input.forceActiveFocus()
    }
  }

  Button {
    text: "+"
    bordered: true
    enabled: root.enabled && root.value < root.to
    onClicked: root.apply(root.value + root.stepSize)
  }
}
