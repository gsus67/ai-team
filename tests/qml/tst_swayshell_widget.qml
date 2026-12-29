import QtQuick
import Quickshell
import qs.core
import "Module" as Module
import "Module/state"

// Two monitors, one widget each, sharing the backend singleton. A panel is opened and closed as
// PanelHost does it: togglePanel() on the open one closes it.
Window {
  id: shell
  visible: true
  onFrameSwapped: if (!started.running && !started.done) started.start()

  property var toggles: [0, 0]
  property var problems: []

  function expect(label, actual, wanted) {
    if (JSON.stringify(actual) !== JSON.stringify(wanted))
      shell.problems.push(label + ": " + JSON.stringify(actual) + " != " + JSON.stringify(wanted))
  }

  function fail(): void {
    AiTeamBackend.handleFinished(1, JSON.stringify({ ok: false, error: "launch failed" }))
  }

  function lastCall(): var {
    return RunLog.calls[RunLog.calls.length - 1]
  }

  function reply(n, extra): string {
    return JSON.stringify(Object.assign({ ok: true, data: { usage: [n], roleUsage: { total: n }, memory: { n: n } } }, extra || {}))
  }

  function figures(): var {
    const snapshot = AiTeamBackend.snapshot
    return [snapshot.usage, snapshot.roleUsage, snapshot.memory]
  }

  // A launch before the host has looked for systemd-run; its first look ends without an answer.
  Timer {
    id: started
    property bool done: false
    interval: 0
    onTriggered: {
      done = true
      AiTeamBackend.probeRetryMs = 10
      RunLog.lapses = 1
      second.launchDefault()
      AiTeamBackend.panelOpened()
      AiTeamBackend.panelClosed()
      probed.start()
    }
  }

  Timer {
    id: probed
    interval: 200
    onTriggered: {
      shell.expect("the queued launch runs once the probe answers", RunLog.calls.length, 1)
      shell.expect("it is the launch", RunLog.calls.length && shell.lastCall().args[shell.lastCall().args.length - 1], "launch-default")
      shell.expect("after a second probe", RunLog.probes, 2)

      // Every probe ends without an answer.
      shell.mainRunner = shell.lastCall().runner
      shell.mainRunner.checked = false
      RunLog.lapses = 4
      second.launchDefault()
      unanswered.start()
    }
  }

  Timer {
    id: unanswered
    interval: 300
    onTriggered: {
      shell.expect("gives up without running", RunLog.calls.length, 1)
      shell.expect("after the retries", RunLog.probes, 6)
      shell.expect("opens the panel", shell.toggles, [0, 1])
      shell.expect("with the error", AiTeamBackend.keptError !== "", true)
      shell.toggles = [0, 0]
      AiTeamBackend.error = ""
      AiTeamBackend.keptError = ""
      shell.mainRunner.exists = true
      shell.mainRunner.checked = true
      shell.expect("nothing left queued", RunLog.calls.length, 1)
      regression.start()
    }
  }

  // Opens the panel and answers its status saying a usage writer is at work.
  function openWhileRefreshing(): var {
    AiTeamBackend.panelOpened()
    const asked = shell.lastCall()
    AiTeamBackend.handleFinished(0, shell.reply(1, { usageRefreshing: true }))
    return asked
  }

  function finish(): void {
    console.warn(shell.problems.length ? shell.problems.join("; ") : "WIDGET_PASS")
    Qt.quit()
  }

  property var mainRunner: null
  property var follower: null
  property int asked: 0

  // The follow-up is delayed: each step waits for its timer.
  Timer {
    id: followed
    interval: 200
    onTriggered: {
      try {
        const call = shell.lastCall()
        shell.follower = call.runner
        shell.expect("asked again once", RunLog.calls.length, shell.asked + 1)
        shell.expect("for a status", call.args[call.args.length - 1], "status")
        shell.expect("by another runner", call.runner === shell.mainRunner, false)

        AiTeamBackend.error = "kept"
        AiTeamBackend.operation = { restorePreview: 1 }
        const memory = AiTeamBackend.snapshot.memory
        shell.follower.finished(0, shell.reply(2, { usageRefreshing: true }))
        shell.expect("only the usage figures change", shell.figures(), [[2], { total: 2 }, { n: 1 }])
        shell.expect("the rest keeps its object", AiTeamBackend.snapshot.memory === memory, true)
        shell.expect("the error stays", AiTeamBackend.error, "kept")
        shell.expect("so does the preview", AiTeamBackend.operation, { restorePreview: 1 })
        shell.asked = RunLog.calls.length
        again.start()
      } catch (error) {
        shell.problems.push(error + " " + error.stack)
        shell.finish()
      }
    }
  }

  Timer {
    id: again
    interval: 200
    onTriggered: {
      shell.expect("a follow-up does not follow itself", RunLog.calls.length, shell.asked)
      shell.openWhileRefreshing()
      shell.asked = RunLog.calls.length
      stale.start()
    }
  }

  Timer {
    id: stale
    interval: 200
    onTriggered: {
      shell.expect("asked again", RunLog.calls.length, shell.asked + 1)
      AiTeamBackend.run(["set-language", "es"])
      AiTeamBackend.handleFinished(0, shell.reply(3))
      shell.follower.finished(0, shell.reply(4))
      shell.expect("an answer older than the last command is dropped", AiTeamBackend.snapshot.usage, [3])

      shell.openWhileRefreshing()
      while (AiTeamBackend.panelOpen) AiTeamBackend.panelClosed()
      shell.asked = RunLog.calls.length
      closed.start()
    }
  }

  Timer {
    id: closed
    interval: 200
    onTriggered: {
      shell.expect("a closed panel is not followed up", RunLog.calls.length, shell.asked)
      shell.finish()
    }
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
    interval: 0
    onTriggered: {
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
        AiTeamBackend.panelClosed()

        // A launch with no answer at all: killed by the deadline, silent, or not JSON.
        for (const [code, data] of [[-1, ""], [0, ""], [0, "Traceback"]]) {
          shell.toggles = [0, 0]
          second.launchDefault()
          AiTeamBackend.handleFinished(code, data)
          shell.expect("opens after " + code + " " + data, shell.toggles, [0, 1])
          shell.expect("with an error after " + code + " " + data, AiTeamBackend.error !== "", true)
          shell.expect("and keeps it in the panel", AiTeamBackend.keptError, AiTeamBackend.error)
        }

        AiTeamBackend.usageFollowUpMs = 20
        shell.openWhileRefreshing()
        shell.asked = RunLog.calls.length
        followed.start()
      } catch (error) {
        shell.problems.push(error + " " + error.stack)
        shell.finish()
      }
    }
  }
}
