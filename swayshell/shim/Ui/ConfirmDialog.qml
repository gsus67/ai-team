import QtQuick
import QtQuick.Layouts
import qs.core
import "../Commons"

Item {
  id: root

  property bool opened: false
  property string message: ""
  property string cancelText: ""
  property string confirmText: ""
  property int selectedIndex: 0

  signal canceled()
  signal confirmed()

  visible: opened
  z: 200

  function handleKey(event): bool {
    if (!root.opened) return false
    if (event.key === Qt.Key_Escape) {
      root.canceled()
      return true
    }
    if (event.key === Qt.Key_Left || event.key === Qt.Key_Backtab) {
      root.selectedIndex = 0
      return true
    }
    if (event.key === Qt.Key_Right || event.key === Qt.Key_Tab) {
      root.selectedIndex = 1
      return true
    }
    if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) {
      if (!event.isAutoRepeat) {
        if (root.selectedIndex === 1) root.confirmed()
        else root.canceled()
      }
      return true
    }
    return false
  }

  Rectangle {
    anchors.fill: parent
    color: Qt.alpha(Theme.base, 0.82)
  }

  MouseArea {
    anchors.fill: parent
    hoverEnabled: true
    onClicked: {}
  }

  Rectangle {
    anchors.centerIn: parent
    width: Math.max(Style.space(220), parent.width - 2 * Style.spacing.lg)
    implicitHeight: dialogColumn.implicitHeight + 2 * Style.spacing.huge
    height: Math.min(implicitHeight, parent.height - 2 * Style.spacing.lg)
    radius: Theme.radius
    color: Theme.panelBackground
    border.width: Theme.borderWidth
    border.color: Theme.accent

    ColumnLayout {
      id: dialogColumn
      anchors.fill: parent
      anchors.margins: Style.spacing.huge
      spacing: 2 * Style.spacing.xl

      Text {
        Layout.fillWidth: true
        text: root.message
        textFormat: Text.PlainText
        wrapMode: Text.WordWrap
        color: Theme.text
        font.family: Theme.fontFamily
        font.pixelSize: Theme.bodyFontSize
      }

      RowLayout {
        Layout.fillWidth: true
        spacing: Style.spacing.xxs

        Item { Layout.fillWidth: true }

        Button {
          text: root.cancelText
          bordered: true
          selected: root.selectedIndex === 0
          onClicked: root.canceled()
        }

        Button {
          text: root.confirmText
          bordered: true
          selected: root.selectedIndex === 1
          onClicked: root.confirmed()
        }
      }
    }
  }
}
