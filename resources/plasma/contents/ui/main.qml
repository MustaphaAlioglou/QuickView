pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import org.kde.plasma.plasmoid
import org.kde.kirigami as Kirigami

PlasmoidItem {
    id: root
    Plasmoid.icon: "quickviewowl"
    preferredRepresentation: compactRepresentation
    fullRepresentation: PanelView {
        Layout.minimumWidth: Kirigami.Units.gridUnit * (launcher ? 18 : 24)
        Layout.minimumHeight: Kirigami.Units.gridUnit * 12
        Layout.preferredWidth: Kirigami.Units.gridUnit * (launcher ? 19 : 28)
        Layout.preferredHeight: Kirigami.Units.gridUnit * (launcher ? 12 : 23)
        expanded: root.expanded
        readonly property var config: Plasmoid.configuration
        launcher: config.launcherOnly
        onLauncherChanged: config.launcherOnly = launcher
        onPinnedChanged: root.hideOnWindowDeactivate = !pinned
        onDismiss: root.expanded = false
    }
}
