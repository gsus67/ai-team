pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls as QQC
import qs.core
import "../Commons"

Item {
  id: root

  property string label: ""
  property var options: []
  property string value: ""
  readonly property bool popupOpen: popup.visible
  readonly property Item overlayParent: QQC.Overlay.overlay

  signal changed(string value)

  implicitWidth: Theme.fieldWidth
  implicitHeight: (labelText.visible ? labelText.implicitHeight + Style.spacing.labelGap : 0) + Style.spacing.controlHeight
  opacity: enabled ? 1 : Theme.disabledControlOpacity

  function optionValue(o): string {
    return (o && typeof o === "object") ? String(o.value) : String(o)
  }

  function optionLabel(o): string {
    return (o && typeof o === "object" && o.label !== undefined) ? String(o.label) : String(o)
  }

  function selectedLabel(): string {
    if (!Array.isArray(root.options)) return root.value
    for (let i = 0; i < root.options.length; i++) {
      if (root.optionValue(root.options[i]) === root.value)
        return root.optionLabel(root.options[i])
    }
    return root.value
  }

  function positionPopup(): void {
    const target = popup.parent
    if (!target) return
    const count = Array.isArray(root.options) ? root.options.length : 0
    const popupH = Math.min(Math.max(1, count) * Style.spacing.popupRowHeight + 2 * popup.padding,
                            8 * Style.spacing.popupRowHeight + 2 * popup.padding)
    const popupW = Math.max(trigger.width, Style.space(140))
    const below = trigger.mapToItem(target, 0, trigger.height)
    const above = trigger.mapToItem(target, 0, 0)
    const desiredY = target.height - below.y >= popupH || target.height - below.y >= above.y
      ? below.y
      : Math.max(0, above.y - popupH)
    popup.width = Math.min(popupW, target.width)
    popup.height = Math.min(popupH, target.height)
    popup.x = Math.max(0, Math.min(below.x, Math.max(0, target.width - popup.width)))
    popup.y = Math.max(0, Math.min(desiredY, Math.max(0, target.height - popup.height)))
  }

  function open(): void {
    if (!root.enabled) return
    root.positionPopup()
    if (Array.isArray(root.options)) {
      const idx = root.options.findIndex(item => root.optionValue(item) === root.value)
      list.currentIndex = idx >= 0 ? idx : 0
    }
    popup.open()
    list.forceActiveFocus()
  }

  function close(): void {
    popup.close()
  }

  function toggle(): void {
    if (popup.visible) root.close()
    else root.open()
  }

  function selectValue(nextValue: string): void {
    root.value = nextValue
    root.changed(nextValue)
    root.close()
  }

  Text {
    id: labelText
    visible: root.label !== ""
    anchors.left: parent.left
    anchors.right: parent.right
    anchors.top: parent.top
    text: root.label
    textFormat: Text.PlainText
    elide: Text.ElideRight
    color: Theme.muted
    font.family: Theme.fontFamily
    font.pixelSize: Theme.labelFontSize
  }

  Rectangle {
    id: trigger
    anchors.left: parent.left
    anchors.right: parent.right
    anchors.bottom: parent.bottom
    height: Style.spacing.controlHeight
    radius: Theme.radius
    color: Theme.surface
    border.width: Theme.borderWidth
    border.color: popup.visible || root.activeFocus ? Theme.accent : Theme.muted

    Text {
      anchors.left: parent.left
      anchors.right: chevron.left
      anchors.verticalCenter: parent.verticalCenter
      anchors.leftMargin: Style.spacing.controlPaddingX
      anchors.rightMargin: Style.spacing.xxs
      text: root.selectedLabel()
      textFormat: Text.PlainText
      elide: Text.ElideRight
      color: Theme.text
      font.family: Theme.fontFamily
      font.pixelSize: Theme.bodyFontSize
    }

    Text {
      id: chevron
      anchors.right: parent.right
      anchors.rightMargin: Style.spacing.controlGap
      anchors.verticalCenter: parent.verticalCenter
      text: "▾"
      textFormat: Text.PlainText
      color: Theme.muted
      font.family: Theme.fontFamily
      font.pixelSize: Theme.labelFontSize
    }

    TapHandler {
      enabled: root.enabled
      onTapped: root.toggle()
    }
  }

  QQC.Popup {
    id: popup
    parent: root.overlayParent ? root.overlayParent : root
    padding: Style.spacing.xxs
    closePolicy: QQC.Popup.CloseOnEscape | QQC.Popup.CloseOnPressOutside

    background: Rectangle {
      radius: Theme.radius
      color: Theme.panelBackground
      border.width: Theme.borderWidth
      border.color: Theme.accent
    }

    contentItem: ListView {
      id: list
      clip: true
      boundsBehavior: Flickable.StopAtBounds
      model: root.options
      focus: true

      Keys.onUpPressed: list.decrementCurrentIndex()
      Keys.onDownPressed: list.incrementCurrentIndex()
      Keys.onEscapePressed: root.close()
      Keys.onReturnPressed: {
        if (Array.isArray(root.options) && list.currentIndex >= 0 && list.currentIndex < root.options.length)
          root.selectValue(root.optionValue(root.options[list.currentIndex]))
      }
      Keys.onEnterPressed: {
        if (Array.isArray(root.options) && list.currentIndex >= 0 && list.currentIndex < root.options.length)
          root.selectValue(root.optionValue(root.options[list.currentIndex]))
      }

      delegate: Rectangle {
        id: row
        required property var modelData
        required property int index
        readonly property string itemValue: root.optionValue(row.modelData)
        readonly property bool current: row.itemValue === root.value

        width: list.width
        height: Style.spacing.popupRowHeight
        radius: Theme.radius
        color: row.current
          ? Theme.accent
          : rowHover.hovered || row.index === list.currentIndex ? Theme.surface : Theme.clear

        Text {
          anchors.fill: parent
          anchors.leftMargin: Style.spacing.controlPaddingX
          anchors.rightMargin: Style.spacing.controlPaddingX
          verticalAlignment: Text.AlignVCenter
          text: root.optionLabel(row.modelData)
          textFormat: Text.PlainText
          elide: Text.ElideRight
          color: row.current ? Theme.accentText : Theme.text
          font.family: Theme.fontFamily
          font.pixelSize: Theme.bodyFontSize
          font.bold: row.current
        }

        HoverHandler {
          id: rowHover
          cursorShape: Qt.PointingHandCursor
        }

        TapHandler {
          onTapped: root.selectValue(row.itemValue)
        }
      }
    }
  }
}
