import QtQuick

Rectangle {
    id: sidebar
    color: "#0A0A0E"

    property var items: []
    property int currentIndex: 0
    signal itemSelected(int index)

    readonly property int rowHeight: 42
    readonly property int rowSpacing: 6

    Rectangle {
        width: 1
        height: parent.height
        anchors.right: parent.right
        color: "#1E1F2B"
    }

    Column {
        id: content
        anchors.fill: parent
        anchors.margins: 22
        spacing: 0

        Row {
            spacing: 8
            Text { text: "\u25c8"; color: "#C9BBFB"; font.pixelSize: 22 }
            Text {
                text: "VFS"
                color: "#C9BBFB"
                font.pixelSize: 22
                font.bold: true
                font.family: "Ubuntu"
            }
        }

        Item { width: 1; height: 34 }

        Text {
            text: "WORKSPACE"
            color: "#5C5C74"
            font.pixelSize: 10
            font.bold: true
            font.family: "Ubuntu"
        }

        Item { width: 1; height: 10 }
