pragma ComponentBehavior: Bound
import QtQuick
import "I18n.js" as I18n
import QtQuick.Layouts
import qs.Commons
import qs.Commons as Commons

ColumnLayout {
  id: root
  property var translations: ({})
  // qmllint disable missing-property
  function tr(source, values) { return I18n.tr(root.translations, source, values) }
  // qmllint enable missing-property
  property var info: ({rows: [], notice: ""})
  readonly property var fonts: Style.font
  spacing: Style.space(6)

  Repeater {
    model: root.info.rows || []
    delegate: ColumnLayout {
      id: skill
      required property var modelData
      Layout.fillWidth: true
      spacing: 0

      CompactRow {
        objectName: "design-skill-" + skill.modelData.name
        Layout.fillWidth: true
        label: skill.modelData.name
        status: skill.modelData.status
        switchVisible: false
        navigationEnabled: false
      }
      Text {
        Layout.fillWidth: true
        Layout.leftMargin: Style.space(10)
        text: skill.modelData.purpose + "\n" + [skill.modelData.license, skill.modelData.repo, skill.modelData.commit].join(" · ")
        textFormat: Text.PlainText
        color: Commons.Color.muted
        font.family: root.fonts.family
        font.pixelSize: root.fonts.caption
        wrapMode: Text.WordWrap
      }
    }
  }

  Text {
    objectName: "design-notice"
    Layout.fillWidth: true
    text: root.info.notice || ""
    textFormat: Text.PlainText
    color: Commons.Color.muted
    font.family: root.fonts.family
    font.pixelSize: root.fonts.caption
    wrapMode: Text.WordWrap
  }
}
