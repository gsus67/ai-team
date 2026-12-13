import QtQuick
import qs.core
import "state"

BarModule {
  id: root

  icon: "󰀎"
  tooltip: AiTeamBackend.tr("AI Team")
  hasPanel: true

  MouseArea {
    anchors.fill: parent
    acceptedButtons: Qt.RightButton
    cursorShape: Qt.PointingHandCursor
    onClicked: AiTeamBackend.run(["launch-default"])
  }

  Connections {
    target: AiTeamBackend

    function onOpenRequested() {
      root.togglePanel()
    }
  }
}
