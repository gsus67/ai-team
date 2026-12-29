import QtQuick
import qs.core
import "state"

BarModule {
  id: root

  icon: "󰀎"
  tooltip: AiTeamBackend.tr("AI Team")
  hasPanel: true
  onTogglePanel: AiTeamBackend.opener = root

  function launchDefault(): void {
    AiTeamBackend.opener = root
    AiTeamBackend.run(["launch-default"])
  }

  MouseArea {
    anchors.fill: parent
    acceptedButtons: Qt.RightButton
    cursorShape: Qt.PointingHandCursor
    onClicked: root.launchDefault()
  }

  Connections {
    target: AiTeamBackend

    function onOpenRequested() {
      if (AiTeamBackend.opener === root) root.togglePanel()
    }
  }
}
