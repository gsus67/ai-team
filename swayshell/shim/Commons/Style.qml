pragma Singleton
import QtQuick
import qs.core

QtObject {
  id: root

  component FontMetrics: QtObject {
    readonly property string family: Theme.fontFamily
    readonly property int title: Theme.bodyFontSize + Theme.menuRowSpacing
    readonly property int body: Theme.bodyFontSize
    readonly property int caption: Theme.labelFontSize
    readonly property int icon: Theme.barIconInk
  }

  component SpacingMetrics: QtObject {
    readonly property int xxs: Math.max(1, Math.round(Theme.spacing / 2))
    readonly property int xs: Math.round(Theme.spacing * 0.75)
    readonly property int sm: Theme.spacing
    readonly property int md: Math.round(Theme.spacing * 1.5)
    readonly property int controlHeight: Theme.rowHeight
    readonly property int controlPaddingX: Theme.spacing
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
