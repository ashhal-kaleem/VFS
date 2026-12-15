import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ApplicationWindow {
    id: window
    width: 1280
    height: 800
    visible: true
    title: "VFS \u2014 Qt Quick Prototype"
    color: "#0B0C10"

    property int currentIndex: 0
    readonly property var navItems: [
        { label: "Dashboard", icon: "\u2302" },
        { label: "My Files", icon: "\u25a4" },
        { label: "Recent Files", icon: "\u25f7" },
        { label: "Version History", icon: "\u27f3" },
        { label: "Trash", icon: "\u25b1" },
        { label: "Integrity", icon: "\u2713" },
        { label: "Settings", icon: "\u2699" }
    ]

    RowLayout {
        anchors.fill: parent
        spacing: 0

        Sidebar {
            Layout.preferredWidth: 248
            Layout.fillHeight: true
            items: window.navItems
            currentIndex: window.currentIndex
            onItemSelected: (index) => window.currentIndex = index
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.fillHeight: true
            color: "#0B0C10"

            StackLayout {
                anchors.fill: parent
                anchors.margins: 36
                currentIndex: window.currentIndex

                DashboardView { }

                FileListView {
                    pageTitle: "My Files"
                    subtitle: "Browse and manage files tracked by VFS"
                    fileModel: myFilesModel
                    showBreadcrumb: true
                }

                FileListView {
                    pageTitle: "Recent Files"
                    subtitle: "Files you've opened or changed recently"
                    fileModel: recentFilesModel
                    showBreadcrumb: false
                    modifiedColumnLabel: "Last opened"
                }

                PlaceholderView {
                    label: "Version History"
                    note: "Same timeline concept as the Widgets redesign - not built in this prototype."
                }
                PlaceholderView {
                    label: "Trash"
                    note: "Not built in this prototype."
                }
                PlaceholderView {
                    label: "Integrity"
                    note: "Not built in this prototype."
                }
                PlaceholderView {
                    label: "Settings"
                    note: "Not built in this prototype."
                }
            }
        }
    }
}
