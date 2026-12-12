import QtQuick
import qs.core

Rectangle {
  property real strength: 0.15

  width: parent ? parent.width : 0
  implicitWidth: Theme.rowHeight
  implicitHeight: Theme.borderWidth
  height: Theme.borderWidth
  color: Theme.text
  opacity: strength
}
