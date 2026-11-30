# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'step_startrails_sky.ui'
##
## Created by: Qt User Interface Compiler version 6.12.0
##
## WARNING! All changes made in this file will be lost when recompiling UI file!
################################################################################

from PySide6.QtCore import (QCoreApplication, QDate, QDateTime, QLocale,
    QMetaObject, QObject, QPoint, QRect,
    QSize, QTime, QUrl, Qt)
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QCursor,
    QFont, QFontDatabase, QGradient, QIcon,
    QImage, QKeySequence, QLinearGradient, QPainter,
    QPalette, QPixmap, QRadialGradient, QTransform)
from PySide6.QtWidgets import (QApplication, QLabel, QSizePolicy, QVBoxLayout,
    QWidget)

from startrails.ui.sky_mask_settings import SkyMaskSettings
from . import resources_rc

class Ui_StartrailsSkySettings(object):
    def setupUi(self, StartrailsSkySettings):
        if not StartrailsSkySettings.objectName():
            StartrailsSkySettings.setObjectName(u"StartrailsSkySettings")
        self.layout = QVBoxLayout(StartrailsSkySettings)
        self.layout.setObjectName(u"layout")
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.description = QLabel(StartrailsSkySettings)
        self.description.setObjectName(u"description")
        self.description.setWordWrap(True)

        self.layout.addWidget(self.description)

        self.maskSettings = SkyMaskSettings(StartrailsSkySettings)
        self.maskSettings.setObjectName(u"maskSettings")

        self.layout.addWidget(self.maskSettings)


        self.retranslateUi(StartrailsSkySettings)

        QMetaObject.connectSlotsByName(StartrailsSkySettings)
    # setupUi

    def retranslateUi(self, StartrailsSkySettings):
        self.description.setText(QCoreApplication.translate("StartrailsSkySettings", u"<b>Optional</b>. The same mask applies to every frame.", None))
        pass
    # retranslateUi

Ui_startrailsSkySettings = Ui_StartrailsSkySettings
