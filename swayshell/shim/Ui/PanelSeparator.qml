import QtQuick
import qs.core
import "../Commons"

Rectangle {
  property real strength: 0.15

  width: parent ? parent.width : 0
  implicitWidth: Style.spacing.controlHeight
  implicitHeight: Theme.borderWidth
  height: Theme.borderWidth
  color: Theme.text
  opacity: strength
}
