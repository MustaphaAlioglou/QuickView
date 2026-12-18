pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import org.kde.plasma.components as PC
import org.kde.plasma.workspace.dbus as DBus
import org.kde.kirigami as Kirigami

ColumnLayout {
    id: root
    property bool launcher: false
    property bool pinned: false
    property bool floatingMode: false
    readonly property color amber: "#feb802"
    signal detach()
    property bool showing: visible
    property string saved: ""
    property string error: ""
    property bool loaded: false
    property bool busy: false
    readonly property bool dirty: loaded && note.text !== saved
    signal dismiss()

    function call(method, args, done) {
        const reply = DBus.SessionBus.asyncCall({
            service: "org.quickview.Panel", path: "/Panel", iface: "org.quickview.Panel",
            member: method, arguments: args.map(value => new DBus.string(value))
        })
        reply.finished.connect(() => {
            if (reply.isError) {
                error = qsTr("Start Quick View, then retry.")
                busy = false
            } else {
                done(reply.value)
            }
            reply.destroy()
        })
    }

    function refresh() {
        if (busy || dirty || launcher || !showing) return
        busy = true
        call("load", [], result => {
            busy = false
            if (dirty) { save(); return }
            error = result[0]
            if (error) return
            saved = result[1]
            if (note.text !== saved) note.text = saved
            loaded = true
        })
    }

    function save() {
        if (busy || !dirty) return
        const sent = note.text
        busy = true
        call("writeDraft", [saved, sent], message => {
            busy = false
            error = message
            if (error) return
            saved = sent
            if (dirty) save()
        })
    }

    function launch(method) {
        call(method, [], () => {
            error = ""
            if (!pinned) dismiss()
        })
    }

    Component.onCompleted: refresh()
    onShowingChanged: {
        if (showing) {
            refresh()
            if (!launcher) note.forceActiveFocus()
        } else save()
    }
    Timer { id: autosave; interval: 350; onTriggered: root.save() }
    Timer {
        interval: 1500
        repeat: true
        running: root.showing && !root.launcher && !root.error && !root.dirty
        onTriggered: root.refresh()
    }

    RowLayout {
        Layout.fillWidth: true
        Layout.margins: Kirigami.Units.smallSpacing * 2
        Kirigami.Icon {
            source: "quickviewowl"
            implicitWidth: 30
            implicitHeight: implicitWidth
        }
        PC.Label {
            Layout.fillWidth: true
            text: root.launcher ? qsTr("Quick View") : qsTr("Scratchpad")
            font.bold: true
            elide: Text.ElideRight
        }
        RowLayout {
            id: headerActions
            visible: !root.launcher
            Layout.rightMargin: Kirigami.Units.smallSpacing * 2
        }
        Tool {
            objectName: "mode"
            icon.name: root.launcher ? "password-show-off" : "password-show-on"
            label: root.launcher ? qsTr("Show scratchpad") : qsTr("Show shortcuts")
            enabled: !root.dirty
            onClicked: {
                root.launcher = !root.launcher
                if (!root.launcher) root.refresh()
            }
        }
        Tool { icon.name: "window-pin"; label: qsTr("Keep open"); checkable: true; onToggled: root.pinned = checked }
        Tool {
            objectName: "float"
            icon.name: root.floatingMode ? "window-restore" : "window-new"
            label: root.floatingMode ? qsTr("Return to panel") : qsTr("Float in a window")
            onClicked: root.detach()
        }
    }
    Rectangle { Layout.fillWidth: true; implicitHeight: 2; color: root.amber }
    RowLayout {
        visible: root.error !== ""
        PC.Label { Layout.fillWidth: true; text: root.error; textFormat: Text.PlainText; wrapMode: Text.Wrap }
        PC.Button { visible: !root.launcher; text: qsTr("Retry"); onClicked: root.dirty ? root.save() : root.refresh() }
        PC.Button {
            visible: root.dirty
            text: qsTr("Discard edits")
            onClicked: { note.text = root.saved; root.refresh() }
        }
    }
    PC.ScrollView {
        Layout.fillHeight: true
        Layout.fillWidth: true
        visible: !root.launcher
        PC.TextArea {
            id: note
            padding: Kirigami.Units.smallSpacing * 2
            color: root.Kirigami.Theme.textColor
            selectionColor: root.amber
            selectedTextColor: "#232627"
            objectName: "note"
            Accessible.name: qsTr("Scratchpad")
            PC.Label {
                x: note.padding
                y: note.padding
                visible: !note.length && !note.preeditText
                text: qsTr("Write a note…")
                opacity: 0.7
            }
            readOnly: !root.loaded
            textFormat: TextEdit.PlainText
            wrapMode: TextEdit.Wrap
            background: null
            persistentSelection: true
            onTextChanged: if (root.loaded && text !== root.saved) autosave.restart()
            Keys.onPressed: event => {
                if (event.matches(StandardKey.Save)) { root.save(); event.accepted = true }
            }
        }
    }
    component Tool: PC.ToolButton {
        required property string label
        icon.color: checked || hovered || visualFocus ? root.amber : root.Kirigami.Theme.textColor
        Accessible.name: label
        PC.ToolTip.text: label
        PC.ToolTip.visible: hovered
        focusPolicy: Qt.TabFocus
    }
    RowLayout {
        visible: !root.launcher
        Layout.fillWidth: true
        Repeater {
            model: [["bold", "**", qsTr("Bold")], ["italic", "_", qsTr("Italic")],
                    ["underline", "<u>", qsTr("Underline")], ["strikethrough", "~~", qsTr("Strikethrough")]]
            Tool {
                required property var modelData
                objectName: modelData[0]
                icon.name: "format-text-" + modelData[0]
                label: modelData[2]
                enabled: root.loaded
                onClicked: {
                    const start = note.selectionStart, end = note.selectionEnd, tag = modelData[1]
                    note.insert(end, tag === "<u>" ? "</u>" : tag)
                    note.insert(start, tag)
                    note.select(start + tag.length, end + tag.length)
                    note.forceActiveFocus()
                }
            }
        }
        PC.Label {
            Layout.fillWidth: true
            horizontalAlignment: Text.AlignRight
            opacity: 0.75
            text: root.error || !root.loaded ? "" : root.dirty ? qsTr("Saving…") : qsTr("Autosaved")
        }
        Tool { icon.name: "edit-clear"; label: qsTr("Clear note"); enabled: note.length > 0; onClicked: note.remove(0, note.length) }
    }
    GridLayout {
        parent: root.launcher ? root : headerActions
        columns: root.launcher ? 1 : 3
        Layout.fillWidth: root.launcher
        Layout.margins: root.launcher ? Kirigami.Units.smallSpacing : 0
        component ActionButton: PC.Button {
            id: action
            Layout.fillWidth: root.launcher
            PC.ToolTip.text: text
            PC.ToolTip.visible: !root.launcher && hovered
            flat: true
            contentItem: RowLayout {
                spacing: 7
                Image {
                    source: action.icon.source
                    Layout.preferredWidth: 20
                    Layout.preferredHeight: 20
                    mipmap: true
                }
                PC.Label { visible: root.launcher; text: action.text; Layout.fillWidth: true; elide: Text.ElideRight }
            }
        }
        ActionButton {
            objectName: "open"
            text: root.launcher ? qsTr("Open Scratchpad") : qsTr("Full editor")
            icon.source: Qt.resolvedUrl("../images/documents.png")
            enabled: !root.dirty
            onClicked: root.launch("openScratchpad")
        }
        ActionButton { text: qsTr("Preview Clipboard"); icon.source: Qt.resolvedUrl("../images/focus.png"); onClicked: root.launch("previewClipboard") }
        ActionButton { text: qsTr("Settings"); icon.source: Qt.resolvedUrl("../images/general.png"); onClicked: root.launch("settings") }
    }
}
