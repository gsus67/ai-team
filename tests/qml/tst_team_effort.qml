import QtQuick
import QtTest
import Quickshell
import "Plugin" as Plugin

Window {
  visible: true
  width: 500
  onFrameSwapped: if (!regression.started) {
    regression.started = true
    regression.start()
  }
  Timer {
    id: regression
    property bool started: false
    interval: 0
    onTriggered: {
      try {
        test.directClickAfterReload()
        test.hoverThenClick()
        console.log("TEAM_EFFORT_PASS")
      } catch (error) {
        console.error(error, error.stack)
      }
      Qt.quit()
    }
  }
  height: 600

  Component {
    id: teamPage
    Plugin.TeamPage { }
  }

  TestCase {
    id: test
    when: false

    function optionList(object) {
      if (object instanceof ListView)
        return object
      if (object.contentItem) {
        const list = optionList(object.contentItem)
        if (list)
          return list
      }
      for (const child of object.data || []) {
        const list = optionList(child)
        if (list)
          return list
      }
      return null
    }

    function loadPage(effort) {
      return createTemporaryObject(teamPage, parent, {
        width: parent.width,
        info: {
          roles: {code: {agent: "codex", model: "fixture", effort: effort}},
          options: [{agent: "codex", model: "fixture", roles: ["code"],
                     efforts: ["low", "medium", "high"]}]
        }
      })
    }

    function clickEffort(page, from, to, index, hover = false) {
      verify(page)
      const picker = findChild(page, "team-effort-code")
      compare(picker.value, from)
      const commands = []
      page.commandRequested.connect(args => commands.push(args))
      picker.open()
      compare(picker.popupOpen, true)
      const list = optionList(picker)
      if (!list)
        throw new Error("Effort popup ListView not found")
      list.forceLayout()
      verify(list.itemAtIndex(index) !== null)
      const row = list.itemAtIndex(index)
      if (hover) {
        mouseMove(row, row.width / 2, row.height / 2)
        if (Quickshell.env("TEAM_EFFORT_SWAY") === "1")
          verify(row.data.some(child => child instanceof HoverHandler && child.hovered))
        else
          compare(list.currentIndex, index)
        compare(commands.length, 0)
      }
      mouseClick(row, row.width / 2, row.height / 2)
      const expected = [["team-set", "code", "codex", "fixture", "--effort", to]]
      if (JSON.stringify(commands) !== JSON.stringify(expected))
        throw new Error("Expected " + JSON.stringify(expected) + ", got " + JSON.stringify(commands))
      compare(picker.popupOpen, false)
      return commands[0][5]
    }

    function hoverThenClick() {
      const page = loadPage("low")
      clickEffort(page, "low", "medium", 1, true)
      page.destroy()
    }

    function directClickAfterReload() {
      let page = loadPage("low")
      const high = clickEffort(page, "low", "high", 2)
      page.destroy()
      page = loadPage(high)
      const low = clickEffort(page, "high", "low", 0)
      page.destroy()
      page = loadPage(low)
      const picker = findChild(page, "team-effort-code")
      compare(picker.value, "low")
      const commands = []
      page.commandRequested.connect(args => commands.push(args))
      picker.open()
      compare(picker.popupOpen, true)
      keyClick(Qt.Key_Down)
      keyClick(Qt.Key_Return)
      compare(commands, [["team-set", "code", "codex", "fixture", "--effort", "medium"]])
      compare(picker.popupOpen, false)
    }
  }
}
