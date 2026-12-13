import QtQuick
import "state"
import "shim/Ui" as Ui
import "shim/Commons"

Item {
  id: root

  required property var settings
  required property var screen
  required property var services

  readonly property int maxContentHeight: root.screen && root.screen.height > 0
    ? Math.min(Style.space(560), Math.round(root.screen.height * 0.8) - 2 * Style.spacing.panelGap)
    : Style.space(560)
  readonly property int targetContentHeight: harnessContent.page === "settings"
    ? root.maxContentHeight
    : Math.min(root.maxContentHeight, Math.max(Style.space(220), harnessContent.implicitHeight))

  implicitWidth: Style.space(380) + 2 * Style.spacing.panelGap
  implicitHeight: root.targetContentHeight + 2 * Style.spacing.panelGap

  Component.onCompleted: {
    AiTeamBackend.panelOpened()
    harnessContent.forceActiveFocus()
  }

  Component.onDestruction: AiTeamBackend.panelClosed()

  Keys.onPressed: event => {
    const active = toolUninstall.opened ? toolUninstall
      : authorization.opened ? authorization
      : confirmation.opened ? confirmation : null
    if (active && active.handleKey(event)) event.accepted = true
  }

  HarnessContent {
    id: harnessContent
    objectName: "harnessContent"
    anchors.fill: parent
    anchors.margins: Style.spacing.panelGap
    translations: AiTeamBackend.translations
    snapshot: AiTeamBackend.snapshot
    busy: AiTeamBackend.busy
    errorText: AiTeamBackend.error
    message: AiTeamBackend.message
    operation: AiTeamBackend.operation
    onCommandRequested: arguments => AiTeamBackend.run(arguments)
    onErrorDismissed: AiTeamBackend.error = ""
    onRestoreRequested: (commandArgs, explanation) => {
      confirmation.pendingArguments = commandArgs
      confirmation.selectedIndex = 0
      confirmation.message = explanation
      confirmation.opened = true
      confirmation.forceActiveFocus()
    }
    onAuthorizationRequested: (commandArgs, explanation) => {
      authorization.pendingArguments = commandArgs
      authorization.selectedIndex = 0
      authorization.message = explanation
      authorization.opened = true
      authorization.forceActiveFocus()
    }
    onUninstallRequested: (commandArgs, explanation) => {
      toolUninstall.pendingArguments = commandArgs
      toolUninstall.selectedIndex = 0
      toolUninstall.message = explanation
      toolUninstall.opened = true
      toolUninstall.forceActiveFocus()
    }
  }

  MouseArea {
    anchors.fill: harnessContent
    z: 100
    acceptedButtons: Qt.BackButton
    onPressed: harnessContent.goBack()
  }

  Ui.ConfirmDialog {
    id: toolUninstall
    objectName: "tool-uninstall-confirm"
    property var pendingArguments: []
    anchors.fill: parent
    cancelText: AiTeamBackend.tr("Cancelar")
    confirmText: AiTeamBackend.tr("Desinstalar")
    selectedIndex: 0
    onCanceled: { toolUninstall.opened = false; harnessContent.forceActiveFocus() }
    onConfirmed: { toolUninstall.opened = false; AiTeamBackend.run(toolUninstall.pendingArguments); harnessContent.forceActiveFocus() }
    Keys.onPressed: event => { if (toolUninstall.handleKey(event)) event.accepted = true }
  }

  Ui.ConfirmDialog {
    id: authorization
    objectName: "provider-authorization-confirm"
    property var pendingArguments: []
    anchors.fill: parent
    cancelText: AiTeamBackend.tr("Cancelar")
    confirmText: AiTeamBackend.tr("Activar")
    selectedIndex: 0
    onCanceled: { authorization.opened = false; harnessContent.forceActiveFocus() }
    onConfirmed: { authorization.opened = false; AiTeamBackend.run(authorization.pendingArguments); harnessContent.forceActiveFocus() }
    Keys.onPressed: event => { if (authorization.handleKey(event)) event.accepted = true }
  }

  Ui.ConfirmDialog {
    id: confirmation
    objectName: "memory-restore-confirm"
    property var pendingArguments: []
    anchors.fill: parent
    cancelText: AiTeamBackend.tr("Cancelar")
    confirmText: AiTeamBackend.tr("Restaurar")
    selectedIndex: 0
    onCanceled: { confirmation.opened = false; harnessContent.forceActiveFocus() }
    onConfirmed: { confirmation.opened = false; AiTeamBackend.run(confirmation.pendingArguments); harnessContent.forceActiveFocus() }
    Keys.onPressed: event => { if (confirmation.handleKey(event)) event.accepted = true }
  }
}
