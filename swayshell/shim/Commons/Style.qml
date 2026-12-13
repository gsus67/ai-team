pragma Singleton
import QtQuick
import qs.core

QtObject {
  id: root

  component FontMetrics: QtObject {
    readonly property string family: Theme.fontFamily
    readonly property int body: 12
    readonly property int caption: body - 1
    readonly property int title: body + 2
    readonly property int icon: Theme.barIconInk
  }

  component SpacingMetrics: QtObject {
    readonly property int xxs: 2
    readonly property int xs: 3
    readonly property int sm: 4
    readonly property int md: 6
    readonly property int lg: 8
    readonly property int xl: 10
    readonly property int xxl: 12
    readonly property int xxxl: 14
    readonly property int huge: 18
    readonly property int controlGap: 8
    readonly property int controlPaddingX: 10
    readonly property int rowPaddingX: 12
    readonly property int panelGap: 14
    readonly property int controlHeight: Theme.rowHeight
    readonly property int popupRowHeight: Theme.rowHeight
    readonly property int labelGap: Math.max(1, Math.round(Theme.spacing / 2))
  }

  readonly property FontMetrics font: FontMetrics {}
  readonly property SpacingMetrics spacing: SpacingMetrics {}
  readonly property int cornerRadius: Theme.radius

  function space(px: real): int {
    return Math.round(px)
  }

  function hoverFillFor(base, accent): color {
    const tone = base !== undefined ? base : (accent !== undefined ? accent : Theme.text)
    return Qt.alpha(tone, 0.10)
  }

  function selectedFillFor(base, accent): color {
    const tone = accent !== undefined ? accent : (base !== undefined ? base : Theme.accent)
    return Qt.alpha(tone, 0.18)
  }
}
