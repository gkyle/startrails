# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'step_startrails_detect_streaks.ui'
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
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox,
    QDoubleSpinBox, QFrame, QHBoxLayout, QLabel,
    QPushButton, QSizePolicy, QToolButton, QVBoxLayout,
    QWidget)

from startrails.ui.checkbox_label import CheckboxLabel
import resources_rc

class Ui_DetectSettings(object):
    def setupUi(self, DetectSettings):
        if not DetectSettings.objectName():
            DetectSettings.setObjectName(u"DetectSettings")
        DetectSettings.resize(232, 206)
        self.layout = QVBoxLayout(DetectSettings)
        self.layout.setSpacing(6)
        self.layout.setObjectName(u"layout")
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.runLayout = QHBoxLayout()
        self.runLayout.setSpacing(0)
        self.runLayout.setObjectName(u"runLayout")
        self.run = QPushButton(DetectSettings)
        self.run.setObjectName(u"run")
        self.run.setEnabled(False)
        self.run.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.run.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.runLayout.addWidget(self.run)

        self.advancedToggle = QToolButton(DetectSettings)
        self.advancedToggle.setObjectName(u"advancedToggle")
        self.advancedToggle.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.advancedToggle.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.advancedToggle.setCheckable(True)
        self.advancedToggle.setChecked(True)
        self.advancedToggle.setArrowType(Qt.ArrowType.DownArrow)

        self.runLayout.addWidget(self.advancedToggle)


        self.layout.addLayout(self.runLayout)

        self.advancedBody = QWidget(DetectSettings)
        self.advancedBody.setObjectName(u"advancedBody")
        self.advancedLayout = QVBoxLayout(self.advancedBody)
        self.advancedLayout.setSpacing(6)
        self.advancedLayout.setObjectName(u"advancedLayout")
        self.advancedLayout.setContentsMargins(0, 0, 0, 0)
        self.modelRow = QHBoxLayout()
        self.modelRow.setSpacing(8)
        self.modelRow.setObjectName(u"modelRow")
        self.modelLabel = QLabel(self.advancedBody)
        self.modelLabel.setObjectName(u"modelLabel")

        self.modelRow.addWidget(self.modelLabel)

        self.model = QComboBox(self.advancedBody)
        self.model.setObjectName(u"model")
        self.model.setMinimumContentsLength(10)
        self.model.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)

        self.modelRow.addWidget(self.model)

        self.modelRow.setStretch(1, 1)

        self.advancedLayout.addLayout(self.modelRow)

        self.fields = QVBoxLayout()
        self.fields.setSpacing(8)
        self.fields.setObjectName(u"fields")
        self.fields.setContentsMargins(0, 0, 0, 0)
        self.confidenceRow = QHBoxLayout()
        self.confidenceRow.setObjectName(u"confidenceRow")
        self.confidenceLabel = QLabel(self.advancedBody)
        self.confidenceLabel.setObjectName(u"confidenceLabel")

        self.confidenceRow.addWidget(self.confidenceLabel)

        self.confidence = QDoubleSpinBox(self.advancedBody)
        self.confidence.setObjectName(u"confidence")
        self.confidence.setStyleSheet(u"")
        self.confidence.setMaximum(1.000000000000000)
        self.confidence.setSingleStep(0.050000000000000)
        self.confidence.setValue(0.300000000000000)

        self.confidenceRow.addWidget(self.confidence, 0, Qt.AlignmentFlag.AlignRight)


        self.fields.addLayout(self.confidenceRow)

        self.mergeRow = QHBoxLayout()
        self.mergeRow.setObjectName(u"mergeRow")
        self.mergeLabel = QLabel(self.advancedBody)
        self.mergeLabel.setObjectName(u"mergeLabel")

        self.mergeRow.addWidget(self.mergeLabel)

        self.detectMergeContainer = QFrame(self.advancedBody)
        self.detectMergeContainer.setObjectName(u"detectMergeContainer")
        self.detectMergeLayout = QHBoxLayout(self.detectMergeContainer)
        self.detectMergeLayout.setSpacing(2)
        self.detectMergeLayout.setObjectName(u"detectMergeLayout")
        self.detectMergeLayout.setContentsMargins(0, 0, 0, 0)
        self.detectMergeNMS = QPushButton(self.detectMergeContainer)
        self.detectMergeGroup = QButtonGroup(DetectSettings)
        self.detectMergeGroup.setObjectName(u"detectMergeGroup")
        self.detectMergeGroup.addButton(self.detectMergeNMS)
        self.detectMergeNMS.setObjectName(u"detectMergeNMS")
        self.detectMergeNMS.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.detectMergeNMS.setCheckable(True)
        self.detectMergeNMS.setChecked(True)

        self.detectMergeLayout.addWidget(self.detectMergeNMS)

        self.detectMergeNMM = QPushButton(self.detectMergeContainer)
        self.detectMergeGroup.addButton(self.detectMergeNMM)
        self.detectMergeNMM.setObjectName(u"detectMergeNMM")
        self.detectMergeNMM.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.detectMergeNMM.setCheckable(True)

        self.detectMergeLayout.addWidget(self.detectMergeNMM)

        self.detectMergeCollinear = QPushButton(self.detectMergeContainer)
        self.detectMergeGroup.addButton(self.detectMergeCollinear)
        self.detectMergeCollinear.setObjectName(u"detectMergeCollinear")
        self.detectMergeCollinear.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.detectMergeCollinear.setCheckable(True)

        self.detectMergeLayout.addWidget(self.detectMergeCollinear)


        self.mergeRow.addWidget(self.detectMergeContainer, 0, Qt.AlignmentFlag.AlignRight)


        self.fields.addLayout(self.mergeRow)

        self.thresholdRow = QHBoxLayout()
        self.thresholdRow.setObjectName(u"thresholdRow")
        self.thresholdLabel = QLabel(self.advancedBody)
        self.thresholdLabel.setObjectName(u"thresholdLabel")

        self.thresholdRow.addWidget(self.thresholdLabel)

        self.mergeThreshold = QDoubleSpinBox(self.advancedBody)
        self.mergeThreshold.setObjectName(u"mergeThreshold")
        self.mergeThreshold.setStyleSheet(u"")
        self.mergeThreshold.setMaximum(1.000000000000000)
        self.mergeThreshold.setSingleStep(0.050000000000000)
        self.mergeThreshold.setValue(0.200000000000000)

        self.thresholdRow.addWidget(self.mergeThreshold, 0, Qt.AlignmentFlag.AlignRight)


        self.fields.addLayout(self.thresholdRow)

        self.useGPURow = QHBoxLayout()
        self.useGPURow.setObjectName(u"useGPURow")
        self.useGPULabel = CheckboxLabel(self.advancedBody)
        self.useGPULabel.setObjectName(u"useGPULabel")
        self.useGPULabel.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))

        self.useGPURow.addWidget(self.useGPULabel)

        self.useGPU = QCheckBox(self.advancedBody)
        self.useGPU.setObjectName(u"useGPU")
        self.useGPU.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.useGPU.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.useGPU.setChecked(True)

        self.useGPURow.addWidget(self.useGPU, 0, Qt.AlignmentFlag.AlignRight)


        self.fields.addLayout(self.useGPURow)


        self.advancedLayout.addLayout(self.fields)


        self.layout.addWidget(self.advancedBody)

        self.error = QLabel(DetectSettings)
        self.error.setObjectName(u"error")
        self.error.setWordWrap(True)

        self.layout.addWidget(self.error)

#if QT_CONFIG(shortcut)
        self.modelLabel.setBuddy(self.model)
        self.confidenceLabel.setBuddy(self.confidence)
        self.thresholdLabel.setBuddy(self.mergeThreshold)
        self.useGPULabel.setBuddy(self.useGPU)
#endif // QT_CONFIG(shortcut)

        self.retranslateUi(DetectSettings)

        QMetaObject.connectSlotsByName(DetectSettings)
    # setupUi

    def retranslateUi(self, DetectSettings):
        self.run.setText(QCoreApplication.translate("DetectSettings", u"Detect Streaks", None))
#if QT_CONFIG(tooltip)
        self.advancedToggle.setToolTip(QCoreApplication.translate("DetectSettings", u"Advanced settings", None))
#endif // QT_CONFIG(tooltip)
#if QT_CONFIG(accessibility)
        self.advancedToggle.setAccessibleName(QCoreApplication.translate("DetectSettings", u"Advanced settings", None))
#endif // QT_CONFIG(accessibility)
        self.advancedToggle.setText("")
        self.modelLabel.setText(QCoreApplication.translate("DetectSettings", u"Model", None))
#if QT_CONFIG(accessibility)
        self.model.setAccessibleName(QCoreApplication.translate("DetectSettings", u"Streak detection model", None))
#endif // QT_CONFIG(accessibility)
        self.confidenceLabel.setText(QCoreApplication.translate("DetectSettings", u"Confidence", None))
#if QT_CONFIG(accessibility)
        self.confidence.setAccessibleName(QCoreApplication.translate("DetectSettings", u"Confidence threshold", None))
#endif // QT_CONFIG(accessibility)
        self.mergeLabel.setText(QCoreApplication.translate("DetectSettings", u"Merging", None))
        self.detectMergeNMS.setText(QCoreApplication.translate("DetectSettings", u" NMS ", None))
        self.detectMergeNMM.setText(QCoreApplication.translate("DetectSettings", u" Greedy NMM ", None))
#if QT_CONFIG(tooltip)
        self.detectMergeCollinear.setToolTip(QCoreApplication.translate("DetectSettings", u"Orientation-aware collinear OBB merging (keeps crossing streaks separate)", None))
#endif // QT_CONFIG(tooltip)
        self.detectMergeCollinear.setText(QCoreApplication.translate("DetectSettings", u" COL ", None))
#if QT_CONFIG(tooltip)
        self.thresholdLabel.setToolTip(QCoreApplication.translate("DetectSettings", u"Merge threshold", None))
#endif // QT_CONFIG(tooltip)
        self.thresholdLabel.setText(QCoreApplication.translate("DetectSettings", u"Merge Threshold", None))
#if QT_CONFIG(accessibility)
        self.mergeThreshold.setAccessibleName(QCoreApplication.translate("DetectSettings", u"Merge threshold", None))
#endif // QT_CONFIG(accessibility)
        self.useGPULabel.setText(QCoreApplication.translate("DetectSettings", u"Use GPU", None))
#if QT_CONFIG(accessibility)
        self.useGPU.setAccessibleName(QCoreApplication.translate("DetectSettings", u"Use GPU for detection", None))
#endif // QT_CONFIG(accessibility)
        self.useGPU.setText("")
        self.error.setText("")
        pass
    # retranslateUi

