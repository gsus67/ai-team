pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import qs.Ui as Ui

Item {
  id: root
  property alias label: dropdown.label
  property string value: ""
  property alias options: dropdown.options
  readonly property bool popupOpen: dropdown.popupOpen
  signal changed(string value)

  implicitWidth: dropdown.implicitWidth
  implicitHeight: dropdown.implicitHeight

  function open() { dropdown.open() }
  function close() { dropdown.close() }

  // The native popup closes on any outside press, including its own trigger,
  // so the release would reopen it. Ignore the click that closed it.
  property real closedAt: 0
  onPopupOpenChanged: if (!popupOpen) root.closedAt = Date.now()
  onVisibleChanged: if (!visible) root.close()

  // Omarchy's Dropdown can confirm its old index when a row is clicked
  // without pointer movement. Resolve taps against the native list instead.
  // This lookup depends on Omarchy's internal Popup/ListView structure.
  function popupList(item: Item): ListView {
    for (const child of item.data) {
      if (child instanceof Popup && child.contentItem instanceof ListView)
        return child.contentItem
      if (child instanceof Item) {
        const list = root.popupList(child)
        if (list)
          return list
      }
    }
    return null
  }

  Component {
    id: rowTapHandler
    Item {
      id: hitArea
      required property ListView list
      anchors.fill: parent
      TapHandler {
        onTapped: eventPoint => {
          const list = hitArea.list
          const position = list.contentItem.mapFromItem(hitArea, eventPoint.position)
          const index = list.indexAt(position.x, position.y)
          if (index >= 0) {
            root.changed(dropdown.optionValue(root.options[index]))
            root.close()
          }
        }
      }
    }
  }

  Ui.Dropdown {
    id: dropdown
    objectName: root.objectName
    anchors.fill: parent
    value: root.value
    Component.onCompleted: {
      // The SwayShell shim already selects the tapped row via selectValue.
      if ("selectValue" in dropdown)
        return
      const list = root.popupList(dropdown)
      if (list)
        rowTapHandler.createObject(list, {list: list})
      else
        console.warn("RoomyDropdown: Omarchy Dropdown popup ListView not found")
    }
    onChanged: value => {
      root.changed(value)
      // The native control writes value before emitting changed. Restore its
      // binding so backend replies and resets still update the selected label.
      dropdown.value = Qt.binding(() => root.value)
    }
  }
  MouseArea {
    anchors.fill: dropdown
    enabled: dropdown.enabled
    cursorShape: Qt.PointingHandCursor
    onClicked: if (Date.now() - root.closedAt > 250) dropdown.toggle()
  }
}
