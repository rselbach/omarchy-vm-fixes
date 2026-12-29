import QtQuick

Window {
    width: 260
    height: 80
    visible: true
    title: "VMware graphics check"
    color: "#18212a"

    Rectangle {
        color: "#9cdbbe"
        height: 4
        NumberAnimation on width { from: 0; to: 260; duration: 800 }
    }
    Text {
        anchors.centerIn: parent
        color: "white"
        text: "Testing Wayland + OpenGL"
    }

    property int frames: 0
    onFrameSwapped: frames++
    Timer {
        running: true
        interval: 1000
        onTriggered: {
            console.log("Presented frames:", frames)
            Qt.exit(frames >= 5 ? 0 : 1)
        }
    }
}
