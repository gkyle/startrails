"""Composition of the sidebar's Designer forms."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget
from startrails.lib.file import OutputFile, filled_output, preferred_stacked_output
from startrails.lib.project_startrails import Project
from .file_manager import FileSection
from .steps import StepCard
from .steps_startrails import (
    DetectSettings, ReviewSettings, StackSettings, FillSettings, AdditionalToolsSettings, SkySettings,
)
from .theme import system_theme


class Sidebar(QWidget):
    def __init__(self, parent=None, app=None, ui=None):
        if not isinstance(parent, QWidget) and parent is not None:
            # Called as Sidebar(app, parent) or Sidebar(app)
            app, parent = parent, app
        super().__init__(parent if isinstance(parent, QWidget) else None)
        self.app = app
        if ui is None and hasattr(parent, "sidebar") and not isinstance(parent, Sidebar):
            ui = parent

        if ui is not None:
            self.ui = ui
            self.inputs = FileSection("Input Files", inputs=True, ui=ui, prefix="inputFiles")
            self.outputs = FileSection("Output Files", inputs=False, ui=ui, prefix="outputFiles")
            self.detect = DetectSettings(app, ui=ui)
            self.review = ReviewSettings(app, ui=ui)
            self.stack = StackSettings(app, ui=ui)
            self.fill = FillSettings(ui=ui)
            self.tools = AdditionalToolsSettings(ui=ui)
            if hasattr(self.tools, "ui"):
                self.tools.ui.showDeletedMasks = getattr(self.review.ui, "showDeletedMasks", None)
            self.exports = self.tools
            self.detectCard = StepCard("Detect Streaks", self.detect, 2, expanded=True, ui=ui, prefix="stepDetect")
            self.stackCard = StepCard("Stack Images", self.stack, 3, ui=ui, prefix="stepStack")
            self.reviewCard = StepCard("Review and Correct", self.review, 4, ui=ui, prefix="stepReview")
            self.fillCard = StepCard("Fill Gaps", self.fill, 5, ui=ui, prefix="stepFill")
            self.toolsCard = StepCard("Contribute and Export", self.tools, ui=ui, prefix="additionalTools")
            self.exportCard = self.toolsCard
            self.update_operations_progress(app)
        else:
            from .ui_sidebar_startrails import Ui_Sidebar
            self.ui = Ui_Sidebar()
            self.ui.setupUi(self)
            self.ui.contentLayout.setAlignment(Qt.AlignTop)
            self.inputs = FileSection("Input Files", inputs=True)
            self.outputs = FileSection("Output Files")
            self.ui.inputLayout.addWidget(self.inputs)
            self.ui.outputLayout.addWidget(self.outputs)
            self.detect = DetectSettings(app)
            self.review = ReviewSettings(app)
            self.stack = StackSettings(app)
            self.fill = FillSettings()
            self.tools = AdditionalToolsSettings()
            if hasattr(self.tools, "ui"):
                self.tools.ui.showDeletedMasks = getattr(self.review.ui, "showDeletedMasks", None)
            self.exports = self.tools
            self.detectCard = StepCard("Detect Streaks", self.detect, 2, expanded=True)
            self.stackCard = StepCard("Stack Images", self.stack, 3)
            self.reviewCard = StepCard("Review and Correct", self.review, 4)
            self.fillCard = StepCard("Fill Gaps", self.fill, 5)
            self.toolsCard = StepCard("Contribute and Export", self.tools)
            self.toolsCard.setSubtitle("Export artifacts")
            self.exportCard = self.toolsCard
            self.ui.detectLayout.addWidget(self.detectCard)
            self.ui.stackLayout.addWidget(self.stackCard)
            self.ui.reviewLayout.addWidget(self.reviewCard)
            self.ui.fillLayout.addWidget(self.fillCard)
            self.ui.toolsLayout.addWidget(self.toolsCard)
            self.update_operations_progress(app)

        self.sky = SkySettings(app)
        self.skySettings = self.sky.ui.maskSettings
        self.skyCard = StepCard("Define Sky Region", self.sky, 1)
        self.skyCard.setSubtitle("Optional")
        self.ui.skyLayout.addWidget(self.skyCard)
        self._step_cards = (self.skyCard, self.detectCard, self.stackCard, self.reviewCard,
                            self.fillCard, self.toolsCard)
        for card in self._step_cards:
            card.expanded.connect(lambda card=card: self._collapse_other_steps(card))

        system_theme().register(self)

    def _collapse_other_steps(self, expanded_card):
        self.inputs.setExpanded(False)
        self.outputs.setExpanded(False)
        for card in self._step_cards:
            if card is not expanded_card and card.ui.toggle.isChecked():
                card.setExpanded(False)

    def init_app(self, app):
        self.app = app
        self.sky.app = app
        self.skySettings.app = app
        self.sky.reset()
        if hasattr(self, "detect") and self.detect is not None:
            self.detect.app = app
            self.detect.reset()
        if hasattr(self, "stack") and self.stack is not None:
            self.stack.app = app
            self.stack.reset()
        if hasattr(self, "review") and self.review is not None:
            self.review.app = app
            self.review.reset()
        self.update_operations_progress(app)

    def refresh_review_counts(self):
        inputs = self.app.getInputFileList() if (self.app and hasattr(self.app, "getInputFileList")) else []
        auto_count = sum(len(f.streaksMasks) for f in inputs if hasattr(f, "streaksMasks") and f.streaksMasks)
        manual_count = sum(len(f.streaksManualMasks) for f in inputs if hasattr(f, "streaksManualMasks") and f.streaksManualMasks)
        deleted_count = sum(len(f.streaksManualDeletedMasks) for f in inputs if hasattr(f, "streaksManualDeletedMasks") and f.streaksManualDeletedMasks)
        self.review.set_counts(auto_count, manual_count, deleted_count)
        return auto_count, manual_count, deleted_count

    def refresh_inputs(self):
        self.detect.refresh_inputs()
        self.stack.refresh_inputs()
        self.refresh_review_counts()

    def reset_settings(self):
        self.sky.reset()
        self.detect.reset()
        self.review.reset()
        self.stack.reset()
        if hasattr(self, "toolsCard") and self.toolsCard is not None:
            self.toolsCard.set_alert(False)

    def update_operations_progress(self, app=None, current_file=None):
        """Update progress bar, status labels, and step status badges."""
        if app is None:
            app = self.app
        inputs = app.getInputFileList() if (app and hasattr(app, "getInputFileList")) else []
        outputs = app.getOutputFileList() if (app and hasattr(app, "getOutputFileList")) else []
        has_inputs = bool(inputs)
        has_masks = any(len(f.streaksMasks) > 0 or len(f.streaksManualMasks) > 0 for f in inputs)
        stacked_output = preferred_stacked_output(outputs)
        has_stacked = stacked_output is not None
        has_filled = filled_output(outputs) is not None

        auto_count, manual_count, deleted_count = self.refresh_review_counts()
        total_detections = auto_count + manual_count
        has_detections = (auto_count + manual_count + deleted_count) > 0
        has_manual = (manual_count + deleted_count) > 0
        if hasattr(self, "toolsCard") and self.toolsCard is not None:
            self.toolsCard.set_alert(has_manual)

        if not has_inputs:
            self.detectCard.setStatus("locked", "Add input files to begin")
        elif has_masks:
            self.detectCard.setStatus("done", "Streak masks detected")
        else:
            self.detectCard.setStatus("ready", "Ready to detect streaks")

        project = app.project if app is not None else Project()
        if hasattr(self, "skyCard"):
            self.skySettings.refresh_inputs(has_source=has_inputs)
            status = "done" if project.sky_mask_path is not None else "ready"
            subtitle = "Sky mask enabled" if status == "done" else "Optional"
            self.skyCard.setStatus(
                status if has_inputs else "locked", subtitle if has_inputs else "Add input files to begin",
            )
            self.stack.ui.includeForeground.setEnabled(project.sky_mask_path is not None)
        has_pending = project.corrections_pending()
        corrections_count = project.corrections_count()
        applied_corrections = project.applied_corrections

        corrections_text = f"{corrections_count} correction" if corrections_count == 1 else f"{corrections_count} corrections"
        has_unapplied_corrections = has_stacked and has_pending

        if not has_inputs:
            self.reviewCard.setStatus("locked", "Add input files to begin")
        elif not has_stacked:
            self.reviewCard.setStatus("ready", corrections_text)
        elif has_pending:
            self.reviewCard.setStatus("ready", f"{applied_corrections} applied · corrections changed")
        elif corrections_count > 0:
            self.reviewCard.setStatus("done", f"{corrections_count} applied")
        else:
            self.reviewCard.setStatus("done", "0 corrections")

        if hasattr(self, "review") and hasattr(self.review, "set_pending_notice_visible"):
            self.review.set_pending_notice_visible(has_unapplied_corrections)

        if not has_inputs:
            self.stackCard.setStatus("locked", "Add input files to begin")
        elif has_unapplied_corrections:
            self.stackCard.setStatus("ready", "Ready · corrections updated")
        elif has_stacked:
            self.stackCard.setStatus("done", "Stacked image generated")
        else:
            self.stackCard.setStatus("ready", "Ready · detection is optional")

        can_compare = has_stacked and has_filled
        self.fillCard.set_before_after_enabled(can_compare)
        if has_filled:
            if has_stacked:
                self.fillCard.setStatus("done", "Gaps filled for stacked image")
            else:
                self.fillCard.setStatus("done", "Gaps filled · stack unavailable")
        elif has_stacked:
            self.fillCard.setStatus("ready", "Ready to fill gaps")
        else:
            self.fillCard.setStatus("locked", "Stack images to fill gaps")

        completed = sum(1 for flag in (
            project.sky_mask_path is not None,
            has_masks, has_stacked and has_masks, has_stacked, has_filled,
        ) if flag)
        self.ui.operationsProgress.setValue(completed)
        self.ui.operationsProgressLabel.setText(f"{completed} of 5 steps complete")
