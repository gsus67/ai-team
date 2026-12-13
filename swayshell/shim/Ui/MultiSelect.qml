pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls as QQC
import qs.core
import "../Commons"

Item {
  id: root

  property bool showLabel: true
  property string label: ""
  property string placeholderText: ""
  property string emptyText: ""
  property string noSelectionText: ""
  property var values: []
  property var options: []
  property string triggerLabel: ""
  readonly property bool popupOpen: popup.visible
  readonly property Item overlayParent: QQC.Overlay.overlay
  readonly property var filteredOptions: {
    const items = Array.isArray(root.options) ? root.options : []
    const needle = searchField.text.trim().toLowerCase()
    if (needle === "") return items
    return items.filter(item => root.optionLabel(item).toLowerCase().indexOf(needle) !== -1)
  }

  signal changed(var values)

  implicitWidth: Theme.fieldWidth
  implicitHeight: (labelText.visible ? labelText.implicitHeight + Style.spacing.labelGap : 0) + Style.spacing.controlHeight
  opacity: enabled ? 1 : Theme.disabledControlOpacity

  function optionValue(o): string {
    return (o && typeof o === "object") ? String(o.value) : String(o)
  }

  function optionLabel(o): string {
    return (o && typeof o === "object" && o.label !== undefined) ? String(o.label) : String(o)
  }

  function isSelected(val: string): bool {
    return Array.isArray(root.values) && root.values.indexOf(val) !== -1
  }

  function selectionLabel() {
    if (root.triggerLabel !== "") return root.triggerLabel
    if (!Array.isArray(root.options) || !Array.isArray(root.values) || root.values.length === 0)
      return root.noSelectionText
    const labels = root.options
      .filter(item => root.isSelected(root.optionValue(item)))
      .map(item => root.optionLabel(item))
    return labels.length > 0 ? labels.join(", ") : root.noSelectionText
  }

  function toggleValue(val: string): void {
    const next = Array.isArray(root.values) ? root.values.slice() : []
    const idx = next.indexOf(val)
    if (idx === -1) next.push(val)
    else next.splice(idx, 1)
    root.values = next
    root.changed(next)
  }

  function positionPopup(): void {
    const target = popup.parent
    if (!target) return
    const count = Math.max(1, root.filteredOptions.length)
    const listH = Math.min(count, 6) * Style.spacing.popupRowHeight
    const popupH = Style.spacing.controlHeight + Style.spacing.xxs + listH + 2 * popup.padding
    const popupW = Math.max(trigger.width, Style.space(200))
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
    popup.open()
  }

  function close(): void {
    popup.close()
  }

  function toggle(): void {
    if (popup.visible) root.close()
    else root.open()
  }

  Text {
    id: labelText
    visible: root.showLabel && root.label !== ""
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
      text: root.selectionLabel()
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
    onClosed: searchField.text = ""

    background: Rectangle {
      radius: Theme.radius
      color: Theme.panelBackground
      border.width: Theme.borderWidth
      border.color: Theme.accent
    }

    contentItem: Column {
      id: body
      spacing: Style.spacing.xxs

      TextField {
        id: searchField
        width: body.width
        placeholderText: root.placeholderText
      }

      Text {
        visible: root.filteredOptions.length === 0
        width: body.width
        height: Style.spacing.popupRowHeight
        verticalAlignment: Text.AlignVCenter
        horizontalAlignment: Text.AlignHCenter
        text: root.emptyText
        textFormat: Text.PlainText
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.labelFontSize
      }

      ListView {
        id: list
        visible: root.filteredOptions.length > 0
        width: body.width
        height: Math.min(root.filteredOptions.length, 6) * Style.spacing.popupRowHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        model: root.filteredOptions

        delegate: Rectangle {
          id: row
          required property var modelData
          readonly property string itemValue: root.optionValue(row.modelData)
          readonly property bool checked: root.isSelected(row.itemValue)

          width: list.width
          height: Style.spacing.popupRowHeight
          radius: Theme.radius
          color: rowHover.hovered ? Theme.surface : Theme.clear

          Text {
            id: mark
            anchors.left: parent.left
            anchors.leftMargin: Style.spacing.controlPaddingX
            anchors.verticalCenter: parent.verticalCenter
            width: Style.space(14)
            text: row.checked ? "✓" : ""
            textFormat: Text.PlainText
            color: Theme.accent
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            font.bold: true
          }

          Text {
            anchors.left: mark.right
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            anchors.rightMargin: Style.spacing.controlPaddingX
            text: root.optionLabel(row.modelData)
            textFormat: Text.PlainText
            elide: Text.ElideRight
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
          }

          HoverHandler {
            id: rowHover
            cursorShape: Qt.PointingHandCursor
          }

          TapHandler {
            onTapped: root.toggleValue(row.itemValue)
          }
        }
      }
    }
  }
}
