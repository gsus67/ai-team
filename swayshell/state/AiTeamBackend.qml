pragma Singleton
import QtQuick
import "../I18n.js" as I18n
import qs.core

Item {
  id: root

  property var snapshot: ({ agents: [], components: [], deferred: [] })
  readonly property var translations: root.snapshot.translations || ({})
  readonly property bool busy: runner.busy
  property string error: ""
  property string message: ""
  property var operation: ({})
  property int openPanels: 0
  readonly property bool panelOpen: openPanels > 0
  // Every monitor has its own widget: only the one used last answers openRequested().
  property Item opener: null
  property string keptError: "" // a failed launch, to show in the panel it opens
  property int generation: 0 // counts run(): a follow-up answered after another command is stale
  // A usage writer started by `status` gives its CLIs 20 s: ask again after that.
  property int usageFollowUpMs: 25000
  property bool launchRequested: false
  property bool reconnectAttempted: false
  property bool reconnectPending: false
  property bool reconcileAttempted: false
  property bool reconcilePending: false
  property var currentArguments: []
  property bool shellRestartScheduled: false
  property var pendingArguments: null // waits for the host to find systemd-run
  property bool followWaiting: false
  property int probeRetries: 0
  property int probeRetryMs: 1000

  signal openRequested()

  // qmllint disable missing-property
  function tr(source, values) { return I18n.tr(root.translations, source, values) }
  // qmllint enable missing-property

  Component.onCompleted: startupTimer.restart()

  function panelOpened(): void {
    // Counted: moving to another monitor may create the new panel before the old one is destroyed.
    root.openPanels += 1
    root.reconcileAttempted = false
    const failure = root.keptError
    root.run(["status"])
    if (failure !== "") root.error = failure
  }

  function panelClosed(): void {
    root.openPanels = Math.max(0, root.openPanels - 1)
  }

  // Some hosts look for a runner's executable only when asked; older ones do it on creation.
  function probe(target): void {
    if (typeof target.check === "function") target.check()
  }

  // A command that never reached the runner is reported as one that failed.
  function abandon(args, code: int): void {
    root.launchRequested = args[0] === "launch-default"
    root.currentArguments = args
    root.error = ""
    root.operation = ({})
    root.handleFinished(code, "")
  }

  // The host gave up looking for systemd-run without an answer.
  function probeUndecided(): void {
    if (root.pendingArguments === null) return
    if (root.probeRetries < 3) {
      root.probeRetries += 1
      probeTimer.restart()
      return
    }
    const queued = root.pendingArguments
    root.pendingArguments = null
    root.probeRetries = 0
    root.abandon(queued, -1)
  }

  function run(args): bool {
    if (runner.busy) return false
    if (!runner.checked) {
      // The status a panel asks for must not replace a queued command.
      if (args[0] !== "status" || root.pendingArguments === null) root.pendingArguments = args
      root.probe(runner)
      return true
    }
    if (!runner.exists) {
      root.abandon(args, 1)
      return false
    }
    messageTimer.restart()
    root.error = ""
    root.keptError = ""
    root.message = ""
    root.operation = ({})
    if (args[0] === "agent-update" || args[0] === "runtime-update")
      root.message = root.tr("Comprobando y actualizando mediante el gestor oficial…")
    else if (args[0] === "agent-install")
      root.message = root.tr("Instalando la CLI con el gestor oficial…")
    else if (args[0] === "agent-uninstall")
      root.message = root.tr("Desinstalando la CLI; tus cuentas y sesiones se conservan…")
    else if (args[0] === "prepare-agent" || (args[0] === "set-agent" && args[2] === "true"))
      root.message = root.tr("Preparando agente e integraciones; se instalará únicamente lo que falte…")
    root.launchRequested = args[0] === "launch-default"
    root.currentArguments = args
    root.generation += 1
    return runner.run(root.unitArguments(args))
  }

  function unitArguments(args): var {
    const script = decodeURIComponent(String(Qt.resolvedUrl("../backend/harness.py")).replace(/^file:\/\//, ""))
    const locale = Qt.locale().name + ".UTF-8"
    return [
      "--user", "--collect", "--wait", "--pipe", "--quiet",
      "-p", "Type=exec",
      "-p", "RuntimeMaxSec=250",
      "--expand-environment=no",
      "--setenv=LANG=" + locale,
      "--setenv=PYTHONDONTWRITEBYTECODE=1",
      "--setenv=PATH",
      "--setenv=WAYLAND_DISPLAY",
      "--setenv=SWAYSOCK",
      "--setenv=DISPLAY",
      "--setenv=XAUTHORITY",
      "--setenv=XDG_CURRENT_DESKTOP",
      "--",
      "/usr/bin/python3", "-B", script
    ].concat(args)
  }

  // The figures a `status` reported as still being read. A second runner asks, so that nothing on the
  // panel is disabled or cleared meanwhile; only those figures are taken from its answer.
  function followUsage(): void {
    if (!root.panelOpen) return // the next opening asks anyway
    if (runner.busy || follower.busy) {
      usageTimer.restart()
      return
    }
    if (!follower.checked) {
      root.followWaiting = true
      root.probe(follower)
      return
    }
    follower.generation = root.generation
    follower.run(root.unitArguments(["status"]))
  }

  function handleFollowUp(data: string): void {
    if (follower.generation !== root.generation || data === "") return
    try {
      const result = JSON.parse(data)
      if (!result.ok || !result.data) return
      // Everything else keeps its object: replacing it would rewrite the fields being typed in.
      const figures = {}
      for (const key of ["usage", "roleUsage"])
        if (result.data[key] !== undefined) figures[key] = result.data[key]
      root.snapshot = Object.assign({}, root.snapshot, figures)
    } catch (parseError) {
      // The panel keeps what it shows; the next command reports its own problems.
    }
  }

  function handleFinished(code: int, data: string): void {
    let answered = false
    if (data !== "") {
      try {
        const result = JSON.parse(data)
        answered = true
        if (result.usageRefreshing && root.currentArguments[0] === "status") usageTimer.restart()
        if (result.data) root.snapshot = result.data
        if (result.data && root.currentArguments[0] === "status" && root.snapshot.needsReconnect && !root.reconnectAttempted)
          root.reconnectPending = true
        else if (result.data && root.currentArguments[0] === "status" && root.panelOpen && root.snapshot.needsReconcile && !root.reconcileAttempted)
          root.reconcilePending = true
        root.operation = result.operation || ({})
        if (result.ok) {
          root.message = result.message || ""
        } else {
          root.error = result.error || root.tr("No se pudo completar la operación.")
          root.message = result.message || ""
        }
        if (root.message !== "") messageTimer.restart()
      } catch (parseError) {
        root.error = root.tr("No se pudo leer la respuesta de AI Team.")
      }
    }
    if (code !== 0 && root.error === "") {
      root.error = code === -1
        ? root.tr("La operación tardó demasiado y se canceló.")
        : root.tr("La operación no pudo completarse.")
    }
    if (!answered && root.launchRequested && root.error === "")
      root.error = root.tr("La operación no pudo completarse.")
    if (root.operation.shellRestart) {
      if (!root.shellRestartScheduled) {
        root.shellRestartScheduled = true
        restartTimer.start()
      }
      return
    }
    if (root.reconnectPending) {
      root.reconnectPending = false
      root.reconnectAttempted = true
      Qt.callLater(() => root.run(["after-update"]))
    } else if (root.reconcilePending) {
      root.reconcilePending = false
      root.reconcileAttempted = true
      Qt.callLater(() => root.run(["reconcile-selected"]))
    }
    // Last, because the panel it opens asks for a status. openRequested() toggles: an open panel
    // already shows the failure.
    if (root.launchRequested && root.error !== "" && !root.panelOpen) {
      root.keptError = root.error
      root.openRequested()
    }
  }

  Timer {
    id: probeTimer
    interval: root.probeRetryMs
    onTriggered: root.probe(runner)
  }

  Timer {
    id: usageTimer
    interval: root.usageFollowUpMs
    onTriggered: root.followUsage()
  }

  Timer {
    id: startupTimer
    interval: 2500
    repeat: false
    onTriggered: root.run(["status"])
  }

  Timer {
    id: restartTimer
    interval: 4000
    repeat: false
    onTriggered: {
      const cli = (root.snapshot.host || ({})).cli || ""
      if (cli !== "") restarter.run(["--user", "--collect", "--quiet", "--", cli, "restart"])
    }
  }

  Timer {
    id: messageTimer
    interval: 4000
    repeat: false
    onTriggered: root.message = ""
  }

  LocalRunner {
    id: runner
    executable: "/usr/bin/systemd-run"
    outputLimit: 8388608
    timeoutMs: 240000
    onCheckedChanged: {
      if (!runner.checked) return
      root.probeRetries = 0
      if (root.pendingArguments !== null) {
        const queued = root.pendingArguments
        root.pendingArguments = null
        root.run(queued)
      }
    }
    onFinished: (code, data) => root.handleFinished(code, data)
  }

  // Not every host has probeEnded().
  Connections {
    target: runner
    ignoreUnknownSignals: true
    function onProbeEnded(): void { root.probeUndecided() }
  }

  LocalRunner {
    id: follower
    property int generation: 0
    executable: "/usr/bin/systemd-run"
    outputLimit: 8388608
    timeoutMs: 240000
    onCheckedChanged: {
      if (follower.checked && root.followWaiting) {
        root.followWaiting = false
        root.followUsage()
      }
    }
    onFinished: (code, data) => root.handleFollowUp(data)
  }

  Connections {
    target: follower
    ignoreUnknownSignals: true
    function onProbeEnded(): void { usageTimer.restart() }
  }

  LocalRunner {
    id: restarter
    executable: "/usr/bin/systemd-run"
  }
}
