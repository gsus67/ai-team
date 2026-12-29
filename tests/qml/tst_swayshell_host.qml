import QtQuick
import Quickshell
import "Module" as Module
import "Module/state"

// The module's own pages over the backend, with the host's LocalRunner running a fake systemd-run.
Window {
  id: shell
  visible: true
  width: 400
  height: 800
  onFrameSwapped: if (!first.running && !first.done) first.start()

  property var problems: []

  function expect(label, actual, wanted) {
    if (JSON.stringify(actual) !== JSON.stringify(wanted))
      shell.problems.push(label + ": " + JSON.stringify(actual) + " != " + JSON.stringify(wanted))
  }

  function find(item, name): var {
    if (item.objectName === name) return item
    for (const child of item.children) {
      const found = shell.find(child, name)
      if (found) return found
    }
    return null
  }

  // The TextInput inside the field: editing it keeps the page's binding, as typing does.
  function input(name): var {
    return shell.find(content, name).children[0]
  }

  function finish(): void {
    console.warn(shell.problems.length ? shell.problems.join("; ") : "WIDGET_PASS")
    Qt.quit()
  }

  Module.HarnessContent {
    id: content
    anchors.fill: parent
    snapshot: AiTeamBackend.snapshot
    translations: AiTeamBackend.translations
  }

  // Nothing has been probed yet: this status has to make the host's runner look for its executable.
  Timer {
    id: first
    property bool done: false
    interval: 0
    onTriggered: {
      done = true
      AiTeamBackend.usageFollowUpMs = 600
      AiTeamBackend.panelOpened()
      typing.start()
    }
  }

  Timer {
    id: typing
    interval: 300
    onTriggered: {
      shell.expect("the first status ran", AiTeamBackend.snapshot.usage, [1])
      shell.input("memory-backup-destination").insert(0, "/typed")
      shell.input("context-compact_at_tokens").insert(0, "9")
      followed.start()
    }
  }

  Timer {
    id: followed
    interval: 800
    onTriggered: {
      shell.expect("the follow-up ran", AiTeamBackend.snapshot.usage, [2])
      shell.expect("the destination being typed stays", shell.input("memory-backup-destination").text, "/typed")
      shell.expect("the limit being typed stays", shell.input("context-compact_at_tokens").text, "9")
      shell.finish()
    }
  }
}
