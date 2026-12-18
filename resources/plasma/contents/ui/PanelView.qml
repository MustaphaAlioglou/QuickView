pragma ComponentBehavior: Bound
import QtQuick
import org.kde.kirigami as Kirigami

Item {
    id: panel
    property alias launcher: popup.launcher
    property alias pinned: popup.pinned
    property bool expanded: true
    signal dismiss()

    // Move the live editor, including its selection, undo stack and pending save.
    Popup {
        id: popup
        parent: floating.visible ? floating.contentItem : panel
        anchors.fill: parent
        anchors.margins: floating.visible ? 5 : 0
        floatingMode: floating.visible
        showing: panel.expanded || floating.visible
        onDismiss: panel.dismiss()
        onDirtyChanged: if (!dirty && floating.closeAfterSave) floating.close()
        onErrorChanged: if (error) floating.closeAfterSave = false
        onDetach: {
            if (floating.visible) {
                floating.close()
            } else {
                floating.show()
                panel.dismiss()
                floating.requestActivate()
            }
        }
    }
    Window {
        id: floating
        property bool closeAfterSave: false
        transientParent: null
        title: qsTr("Quick View")
        color: panel.Kirigami.Theme.backgroundColor
        flags: Qt.Window | (panel.pinned ? Qt.WindowStaysOnTopHint : 0)
        minimumWidth: Kirigami.Units.gridUnit * (panel.launcher ? 17 : 24)
        minimumHeight: Kirigami.Units.gridUnit * 12
        width: Kirigami.Units.gridUnit * (panel.launcher ? 18 : 28)
        height: Kirigami.Units.gridUnit * (panel.launcher ? 12 : 22)
        onClosing: event => {
            closeAfterSave = popup.dirty && !popup.error
            if (popup.dirty) {
                event.accepted = false
                popup.save()
            }
        }
    }
    onExpandedChanged: {
        if (expanded && floating.visible) {
            floating.showNormal()
            floating.requestActivate()
            dismiss()
        }
    }
}
