/*
This is a UI file (.ui.qml) that is intended to be edited in Qt Design Studio only.
It is supposed to be strictly declarative and only uses a subset of QML. If you edit
this file manually, you might introduce QML code that is not supported by Qt Design Studio.
Check out https://doc.qt.io/qtcreator/creator-quick-ui-forms.html for details on .ui.qml files.
*/

import QtQuick 6.4
import QtQuick.Controls 6.4
import DewkGUI

Rectangle {
    width: Constants.width
    height: Constants.height

    color: Constants.backgroundColor

    Text {
        text: qsTr("DewkGUI")
        z: 3
        anchors.verticalCenterOffset: -226
        anchors.horizontalCenterOffset: -288
        anchors.centerIn: parent
        font.family: Constants.font.family
    }

    Rectangle {
        id: rectangle
        x: 0
        y: 0
        width: 514
        height: 28
        color: "#ffffff"
    }

    Frame {
        id: frame
        x: 0
        y: 97
        width: 485
        height: 451

        Button {
            id: button2
            x: 591
            y: -109
            width: 36
            height: 29
            text: qsTr("X")
        }
    }

    Button {
        id: button1
        x: 560
        y: 0
        width: 42
        height: 28
        text: qsTr("Button")
    }
}
