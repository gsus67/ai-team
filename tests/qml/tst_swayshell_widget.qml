import QtQuick
import Quickshell
import "Module" as Module
import "Module/state"

// Two monitors, one widget each, sharing the backend singleton. A panel is opened and closed as
// PanelHost does it: togglePanel() on the open one closes it.
Window {
  id: shell
  visible: true
  onFrameSwapped: if (!regression.running && !regression.done) regression.start()

  property var toggles: [0, 0]
  property var problems: []

  function expect(label, actual, wanted) {
    if (JSON.stringify(actual) !== JSON.stringify(wanted))
      shell.problems.push(label + ": " + JSON.stringify(actual) + " != " + JSON.stringify(wanted))
  }

  function fail(): void {
    AiTeamBackend.handleFinished(1, JSON.stringify({ ok: false, error: "launch failed" }))
  }

  Module.Widget {
    id: first
    onTogglePanel: shell.toggles[0] += 1
  }

  Module.Widget {
    id: second
    onTogglePanel: shell.toggles[1] += 1
  }

  Timer {
    id: regression
    property bool done: false
    interval: 0
    onTriggered: {
      done = true
      try {
        second.launchDefault()
        shell.fail()
        shell.expect("only the clicked widget opens", shell.toggles, [0, 1])

        AiTeamBackend.panelOpened()
        shell.expect("the panel it opens keeps the failure", AiTeamBackend.error, "launch failed")

        first.launchDefault()
        shell.fail()
        shell.expect("an open panel is not toggled closed", shell.toggles, [0, 1])
        shell.expect("the open panel shows the failure", AiTeamBackend.error, "launch failed")

        // The panel moves to another monitor: the new one is created before the old one is destroyed.
        AiTeamBackend.panelOpened()
        AiTeamBackend.panelClosed()
        shell.expect("still open after moving", AiTeamBackend.panelOpen, true)
        AiTeamBackend.panelClosed()
        shell.expect("closed", AiTeamBackend.panelOpen, false)

        AiTeamBackend.panelOpened()
        shell.expect("an old failure does not come back", AiTeamBackend.error, "")
      } catch (error) {
        shell.problems.push(error + " " + error.stack)
      }
      console.warn(shell.problems.length ? shell.problems.join("; ") : "WIDGET_PASS")
      Qt.quit()
    }
  }
}
