pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import "../Commons"

Row {
  id: root

  property var options: []
  property string value: ""
  property real fontSize: Theme.bodyFontSize
  property string fontFamily: Theme.fontFamily
  property bool focusable: true

  signal changed(string value)

  spacing: Style.spacing.xxs

  function optionValue(o): string {
    return (o && typeof o === "object") ? String(o.value) : String(o)
  }

  function optionLabel(o): string {
    return (o && typeof o === "object" && o.label !== undefined) ? String(o.label) : String(o)
  }

  Repeater {
    model: root.options

    delegate: Button {
      required property var modelData
      text: root.optionLabel(modelData)
      selected: root.optionValue(modelData) === root.value
      bordered: true
      enabled: root.enabled
      focusable: root.focusable
      fontFamily: root.fontFamily
      fontSize: root.fontSize
      onClicked: root.changed(root.optionValue(modelData))
    }
  }
}
