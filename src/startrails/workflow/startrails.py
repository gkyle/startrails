"""StarTrails workflow implementation containing star trail stacking and streak detection."""

from __future__ import annotations
import os
from pathlib import Path
import numpy as np
from PIL import Image
from typing import TYPE_CHECKING, Any, Dict, List, Optional
from concurrent.futures import CancelledError, ThreadPoolExecutor

from deferred_import import deferred_import
dsm = deferred_import("startrails.op.startrails.detect_streaks")
fgm = deferred_import("startrails.op.startrails.fill_gaps")

from startrails.lib.file import (
    OP_FILL_GAPS,
    OP_FILL_GAPS_MASK,
    OP_STACKED_KEEP,
    OP_STACKED_REMOVE,
    STACKED_OPERATIONS,
    InputFile,
    OutputFile,
    canonical_output,
    preferred_stacked_output,
)
from startrails.lib.startrails.source_map import locate_sources, output_sidecar, relative_path, signature
from startrails.lib.artifacts import ArtifactTransaction
from startrails.lib.denoise.mask import MaskHandler
from startrails.lib.startrails.defaults import STARTRAILS_DEFAULTS
from startrails.op.startrails.export_masked_images import ExportMaskedImages
from startrails.op.startrails.export_streaks_training import ExportStreaksDetectTraining
from startrails.op.startrails.stack_images import StackImages
from startrails.workflow.base import Workflow
from startrails.workflow.masking import SkyMaskingWorkflowMixin

if TYPE_CHECKING:
    from startrails.app import App
    from startrails.lib.project_startrails import Project


class StarTrailsWorkflow(Workflow, SkyMaskingWorkflowMixin):
    """Workflow controller for the classic StarTrails stacking pipeline."""

    @property
    def mode_name(self) -> str:
        return "startrails"

    @property
    def project(self) -> Project:
        return self.app.project

    def get_sky_reference_file(self) -> Optional[InputFile]:
        project = self.project
        if project.sky_reference_id is not None:
            return next((file for file in project.rawInputFiles if file.sourceId == project.sky_reference_id), None)
        return project.rawInputFiles[0] if project.rawInputFiles else None

    def get_sky_mask(self) -> Optional[np.ndarray]:
        if self.project.sky_mask_path is None:
            return None
        reference = self.get_sky_reference_file()
        if reference is None:
            raise ValueError("The sky mask reference image is no longer in this project. Define the sky again.")
        mask = MaskHandler.load_mask(self.project.get_output_dir() / self.project.sky_mask_path)
        with Image.open(reference.path) as image:
            MaskHandler.binary_region(mask, (image.height, image.width))
        return mask

    def get_processing_sky_region(self) -> Optional[np.ndarray]:
        mask = self.get_sky_mask()
        if mask is not None:
            sky = MaskHandler.binary_region(mask, mask.shape)
            if sky.any() and not sky.all():
                return sky
        return None

    def save_sky_mask(self, mask: np.ndarray) -> None:
        reference = self.get_sky_reference_file()
        if reference is None:
            raise ValueError("Add input images before defining the sky.")
        with Image.open(reference.path) as image:
            sky = MaskHandler.binary_region(mask, (image.height, image.width))
        path = self.project.get_output_dir() / "sky_mask.png"
        if sky.any() and not sky.all():
            with ArtifactTransaction() as transaction:
                MaskHandler.save_mask(mask, transaction.stage(path))
                transaction.commit()
            self.project.sky_mask_path = path.name
        else:
            # Clear and Full Frame both remove the processing restriction.
            self.project.sky_mask_path = None
        self.project.sky_reference_id = reference.sourceId
        self.project.invalidate_sky_processing(clear_detections=True)
        self.save_project()

    def _guard_operation(self, operation) -> None:
        project = self.project
        revision = project.processing_revision
        operation.cancel_check = lambda: project is not self.app.project or revision != project.processing_revision

    def _clear_sky_reference(self) -> None:
        had_mask = self.project.sky_mask_path is not None
        self.project.sky_mask_path = None
        self.project.sky_reference_id = None
        if had_mask:
            self.project.invalidate_sky_processing(clear_detections=True)

    # -------------------------------------------------------------------------
    # Input file operations
    # -------------------------------------------------------------------------

    def getInputFileList(self) -> List[InputFile]:
        if not hasattr(self.project, "rawInputFiles"):
            return []
        return self.project.rawInputFiles

    get_input_file_list = getInputFileList

    def clearInputFileList(self) -> None:
        self.project.rawInputFiles = []
        self.project.foreground_reference_id = STARTRAILS_DEFAULTS.foreground_reference_id
        self._clear_sky_reference()
        self.save_project()

    clear_input_file_list = clearInputFileList

    def appendInputFile(self, basename: str, path: str) -> InputFile:
        file = InputFile(basename, path)
        self.project.rawInputFiles.append(file)
        self.sortInputFiles()
        return file

    append_input_file = appendInputFile

    def addInputFiles(self, paths: List[str], clear: bool = False) -> None:
        """Import one selection and persist once, keeping existing file objects."""
        def make_input(p):
            return InputFile(os.path.basename(p), p)

        if len(paths) > 16:
            with ThreadPoolExecutor(max_workers=16) as pool:
                added = list(pool.map(make_input, paths))
        else:
            added = [make_input(p) for p in paths]

        if clear:
            self.project.rawInputFiles = []
            self.project.foreground_reference_id = STARTRAILS_DEFAULTS.foreground_reference_id
            self._clear_sky_reference()
        self.project.rawInputFiles.extend(added)
        self.sortInputFiles()

    add_input_files = addInputFiles

    def sortInputFiles(self, sortBy: Optional[str] = None, sortOrder: Optional[str] = None) -> None:
        before_foreground_id = self.project.resolved_foreground_source_id()
        if sortBy is not None:
            self.project.sortBy = sortBy
        if sortOrder is not None:
            self.project.sortOrder = sortOrder

        sort_by = self.project.sortBy
        sort_order = self.project.sortOrder
        reverse = (sort_order.lower() == "desc")

        if sort_by in ("name", "filename"):
            self.project.rawInputFiles.sort(
                key=lambda file: (file.basename.lower() if file.basename else "", file.get_mtime()),
                reverse=reverse,
            )
        else:  # "date" default
            self.project.rawInputFiles.sort(
                key=lambda file: (file.get_mtime(), file.basename.lower() if file.basename else ""),
                reverse=reverse,
            )
        if (
            before_foreground_id != self.project.resolved_foreground_source_id()
            and self.project.sky_mask_path is not None
            and not self.project.include_foreground
        ):
            self.project.invalidate_sky_processing(clear_detections=False)
        self.save_project()

    sort_input_files = sortInputFiles

    def removeInputFile(self, file: InputFile) -> None:
        before_foreground_id = self.project.resolved_foreground_source_id()
        self.project.rawInputFiles.remove(file)
        if self.project.foreground_reference_id == file.sourceId:
            self.project.foreground_reference_id = STARTRAILS_DEFAULTS.foreground_reference_id
        if self.project.sky_reference_id == file.sourceId:
            self._clear_sky_reference()
        if (
            before_foreground_id != self.project.resolved_foreground_source_id()
            and self.project.sky_mask_path is not None
            and not self.project.include_foreground
        ):
            self.project.invalidate_sky_processing(clear_detections=False)
        self.save_project()

    remove_input_file = removeInputFile

    def toggleExcludeFromStack(self, file: InputFile) -> None:
        file.excludeFromStack = not file.excludeFromStack
        self.save_project()

    toggle_exclude_from_stack = toggleExcludeFromStack

    # -------------------------------------------------------------------------
    # Output file operations
    # -------------------------------------------------------------------------

    def getOutputFileList(self) -> List[OutputFile]:
        if not hasattr(self.project, "outputFiles"):
            return []
        return self.project.outputFiles

    get_output_file_list = getOutputFileList

    def clearOutputFileList(self) -> None:
        self.project.outputFiles = []
        self.save_project()

    clear_output_file_list = clearOutputFileList

    def appendOutputFile(self, basename, path, operation, fadeGradient=None) -> OutputFile:
        file = OutputFile(basename, path, operation, fadeGradient=fadeGradient)
        self.project.outputFiles.append(file)
        self.save_project()
        return file

    append_output_file = appendOutputFile

    def removeOutputFile(self, file: OutputFile) -> None:
        self.project.outputFiles.remove(file)
        self.save_project()

    remove_output_file = removeOutputFile

    def _upsert_output_file(self, basename, path, operation, fadeGradient=None) -> OutputFile:
        """Return the record for a completed artifact without touching older results first."""
        target_path = os.path.abspath(path)
        existing = next(
            (
                f
                for f in self.project.outputFiles
                if isinstance(f, OutputFile) and os.path.abspath(f.path) == target_path
            ),
            None,
        )
        if existing is None:
            existing = canonical_output(self.project.outputFiles, operation)
        if existing is not None:
            existing.basename = basename
            existing.path = path
            existing.operation = operation
            existing.fadeGradient = fadeGradient
            existing.sourceMap = None
            existing.sourceStack = None
            existing.gapMask = None
            existing.source_stack_signature = None
            return existing
        file = OutputFile(basename, path, operation, fadeGradient=fadeGradient)
        self.project.outputFiles.append(file)
        return file

    def _output_extension(self, operation, fallback_path):
        existing = canonical_output(self.project.outputFiles, operation)
        path = existing.path if existing is not None else fallback_path
        return os.path.splitext(os.path.basename(path))[1]

    def _invalidate_fill_dependents(self, basis_path):
        """Drop fill records produced from a replaced stack while keeping their files."""
        basis = os.path.normcase(os.path.abspath(basis_path))
        retained = []
        for output in self.project.outputFiles:
            if not isinstance(output, OutputFile) or output.operation not in (OP_FILL_GAPS, OP_FILL_GAPS_MASK):
                retained.append(output)
                continue
            source = output_sidecar(output, "sourceStack")
            if source is None or os.path.normcase(os.path.abspath(source)) == basis:
                continue
            retained.append(output)
        self.project.outputFiles = retained

    # -------------------------------------------------------------------------
    # Stacking and Processing Operations
    # -------------------------------------------------------------------------

    def doStack(
        self,
        satellitesRemoved,
        progressBar,
        fade=False,
        fadeAmount=(0.0, 0.0),
        batchSize=None,
        useGPU=True,
    ) -> OutputFile:
        stackImages = StackImages(useGPU)
        self._guard_operation(stackImages)
        sky_mask = self.get_processing_sky_region()
        foreground_reference = (
            self.project.get_foreground_reference()
            if sky_mask is not None and not self.project.include_foreground else None
        )
        filteredInputFiles = self.project.stack_input_files()
        if not filteredInputFiles:
            raise ValueError("Include at least one input image in the stack.")
        applied_corrections = self.project.corrections_count()
        applied_signature = self.project.corrections_signature()
        outDir = str(self.project.get_output_dir())
        operation = OP_STACKED_REMOVE if satellitesRemoved else OP_STACKED_KEEP
        extension = self._output_extension(operation, filteredInputFiles[0].path)
        filename = StackImages.suggestOutFileName(outDir, operation, extension)
        os.makedirs(outDir, exist_ok=True)

        fadeGradient = None
        if fade:
            fadeGradient = StackImages.makeFadeGradient(len(filteredInputFiles), fadeAmount)
        basename = os.path.basename(filename)
        file = OutputFile(basename, filename, operation, fadeGradient=fadeGradient)
        stackImages.addObserver(progressBar)
        self.app.activeOperation = stackImages
        try:
            stackImages.stack(
                filteredInputFiles,
                file,
                satellitesRemoved,
                fade,
                fadeGradient=fadeGradient,
                batchSize=batchSize,
                sky_mask=sky_mask,
                include_foreground=self.project.include_foreground,
                foreground_reference=foreground_reference,
            )
        finally:
            self.app.activeOperation = None
            stackImages.removeObserver(progressBar)
        self._invalidate_fill_dependents(filename)
        record = self._upsert_output_file(basename, filename, operation, fadeGradient=fadeGradient)
        record.sourceMap = file.sourceMap
        record.sourceStack = file.sourceStack
        record.gapMask = file.gapMask
        record.source_stack_signature = file.source_stack_signature
        if satellitesRemoved:
            self.project.applied_corrections = applied_corrections
            self.project.applied_corrections_signature = applied_signature
        self.save_project()
        return record

    do_stack = doStack

    def do_replace_foreground(self, progress_bar=None) -> Optional[OutputFile]:
        """Swap the foreground of existing stacks and their verified gap-filled results."""
        project = self.project
        operation = StackImages(False)
        self._guard_operation(operation)
        reference_id = project.foreground_reference_id
        inputs_changed = operation.cancel_check
        operation.cancel_check = lambda: inputs_changed() or reference_id != project.foreground_reference_id
        sky_mask = self.get_processing_sky_region()
        stacks = [file for file in project.outputFiles if file.operation in STACKED_OPERATIONS]
        if sky_mask is None or project.include_foreground or not stacks:
            return None
        old_signatures = {Path(file.path).resolve(): signature(file.path) for file in stacks}
        dependents = []
        stale = set()
        for file in project.outputFiles:
            if file.operation not in (OP_FILL_GAPS, OP_FILL_GAPS_MASK):
                continue
            basis = output_sidecar(file, "sourceStack")
            basis = basis.resolve() if basis is not None else None
            if basis in old_signatures:
                if file.source_stack_signature == old_signatures[basis]:
                    dependents.append(file)
                else:
                    stale.add(file)
        if progress_bar is not None:
            operation.addObserver(progress_bar)
        self.app.activeOperation = operation
        try:
            new_signatures = operation.replace_foreground(
                stacks, [file for file in dependents if file.operation == OP_FILL_GAPS],
                sky_mask, project.get_foreground_reference(),
            )
        finally:
            self.app.activeOperation = None
            if progress_bar is not None:
                operation.removeObserver(progress_bar)
        for file in dependents:
            file.source_stack_signature = new_signatures[output_sidecar(file, "sourceStack").resolve()]
        project.outputFiles = [file for file in project.outputFiles if file not in stale]
        self.save_project()
        return preferred_stacked_output(project.outputFiles)

    def doDetectStreaks(self, progressBar, useGPU, confThreshold, mergeMethod, mergeThreshold, *, model_name: str) -> None:
        sky_mask = self.get_processing_sky_region()
        import startrails.app as app_module
        dsm_module = getattr(app_module, "dsm", getattr(self.app, "dsm", dsm))
        detectStreaks = dsm_module.DetectStreaks(useGPU, model_name=model_name)
        self._guard_operation(detectStreaks)
        detectStreaks.addObserver(progressBar)
        self.app.activeOperation = detectStreaks
        try:
            detectStreaks.detectStreaks(
                self.getInputFileList(), confThreshold, mergeMethod, mergeThreshold,
                sky_mask=sky_mask,
            )
        finally:
            self.app.activeOperation = None
            detectStreaks.removeObserver(progressBar)
        self.save_project()

    do_detect_streaks = doDetectStreaks

    def doFindBrightFrame(self, x, y, basisFile: OutputFile, progressBar) -> Optional[InputFile]:
        """Compatibility entry point for callers requesting just the best source."""
        result = self.locateSources(x, y, basisFile)
        return result.candidates[0] if result.candidates else None

    do_find_bright_frame = doFindBrightFrame

    def locateSources(self, x, y, basisFile: OutputFile) -> Any:
        return locate_sources(basisFile, list(self.project.rawInputFiles), x, y)

    locate_sources = locateSources

    def doExportTrainingStreaks(self, outDir: str, progressBar) -> None:
        exportStreaksTraining = ExportStreaksDetectTraining()
        exportStreaksTraining.addObserver(progressBar)
        self.app.activeOperation = exportStreaksTraining
        try:
            exportStreaksTraining.cropAndLabelFiles(self.getInputFileList(), outDir)
        finally:
            self.app.activeOperation = None
            exportStreaksTraining.removeObserver(progressBar)

    do_export_training_streaks = doExportTrainingStreaks

    def doContributeTrainingStreaks(
        self,
        progressBar,
        user_email: str | None = None,
        user_comments: str | None = None,
        client=None,
    ) -> dict:
        import tempfile
        from startrails.lib.contrib import ContributionClient, package_training_directory

        if client is None:
            client = ContributionClient()

        with tempfile.TemporaryDirectory() as temp_dir:
            exportStreaksTraining = ExportStreaksDetectTraining()
            exportStreaksTraining.addObserver(progressBar)
            self.app.activeOperation = exportStreaksTraining
            try:
                exportStreaksTraining.cropAndLabelFiles(self.getInputFileList(), temp_dir)
                if exportStreaksTraining.shouldInterrupt():
                    raise CancelledError("Streak training export cancelled")
                zip_bytes, _ = package_training_directory(temp_dir)
                return client.submit_bundle(
                    zip_bytes=zip_bytes,
                    user_email=user_email,
                    user_comments=user_comments,
                    app_version=getattr(self.app, "__version__", "0.1.1"),
                    is_cancelled=exportStreaksTraining.shouldInterrupt,
                )
            finally:
                self.app.activeOperation = None
                exportStreaksTraining.removeObserver(progressBar)

    do_contribute_training_streaks = doContributeTrainingStreaks

    def doExportMaskedImages(self, outDir: str, progressBar) -> None:
        exportMaskedImages = ExportMaskedImages()
        exportMaskedImages.addObserver(progressBar)
        self.app.activeOperation = exportMaskedImages
        try:
            exportMaskedImages.exportMaskedImages(
                self.getInputFileList(), outDir, region_mask=self.get_processing_sky_region(),
            )
        finally:
            self.app.activeOperation = None
            exportMaskedImages.removeObserver(progressBar)

    do_export_masked_images = doExportMaskedImages

    def doFillGaps(self, file: OutputFile, progressBar) -> OutputFile:
        sky_mask = self.get_processing_sky_region()
        import startrails.app as app_module
        fgm_module = getattr(app_module, "fgm", getattr(self.app, "fgm", fgm))
        basis_signature = signature(file.path)
        fillGaps = fgm_module.FillGaps()
        self._guard_operation(fillGaps)
        fillGaps.addObserver(progressBar)
        outDir = str(self.project.get_output_dir())
        os.makedirs(outDir, exist_ok=True)
        fill_extension = self._output_extension(OP_FILL_GAPS, file.path)
        mask_extension = self._output_extension(OP_FILL_GAPS_MASK, file.path)
        filenameFillGaps, fileNameFillGapsMask = fgm_module.FillGaps.suggestOutFileName(
            outDir, fill_extension, mask_extension
        )
        fileFillGaps = OutputFile(os.path.basename(filenameFillGaps), filenameFillGaps, OP_FILL_GAPS)
        fileFillGapsMask = OutputFile(
            os.path.basename(fileNameFillGapsMask), fileNameFillGapsMask, OP_FILL_GAPS_MASK
        )
        self.app.activeOperation = fillGaps
        try:
            fillGaps.fillGaps(file, fileFillGaps, fileFillGapsMask, sky_mask=sky_mask)
        finally:
            self.app.activeOperation = None
            fillGaps.removeObserver(progressBar)
        directory = os.path.dirname(os.path.abspath(fileFillGaps.path))
        source_stack = relative_path(file.path, directory)
        fileFillGaps.fadeGradient = file.fadeGradient
        fileFillGapsMask.fadeGradient = file.fadeGradient
        fileFillGaps.sourceStack = source_stack
        fileFillGapsMask.sourceStack = source_stack
        fileFillGaps.source_stack_signature = basis_signature
        fileFillGapsMask.source_stack_signature = basis_signature
        if file.sourceMap:
            fileFillGaps.sourceMap = relative_path(output_sidecar(file, "sourceMap"), directory)
            fileFillGaps.gapMask = relative_path(fileFillGapsMask.path, directory)
        record = self._upsert_output_file(
            fileFillGaps.basename, fileFillGaps.path, fileFillGaps.operation,
            fadeGradient=fileFillGaps.fadeGradient,
        )
        record.sourceMap = fileFillGaps.sourceMap
        record.sourceStack = fileFillGaps.sourceStack
        record.gapMask = fileFillGaps.gapMask
        record.source_stack_signature = fileFillGaps.source_stack_signature
        mask_record = self._upsert_output_file(
            fileFillGapsMask.basename, fileFillGapsMask.path, fileFillGapsMask.operation,
            fadeGradient=fileFillGapsMask.fadeGradient,
        )
        mask_record.sourceMap = fileFillGapsMask.sourceMap
        mask_record.sourceStack = fileFillGapsMask.sourceStack
        mask_record.gapMask = fileFillGapsMask.gapMask
        mask_record.source_stack_signature = fileFillGapsMask.source_stack_signature
        self.save_project()
        return record

    do_fill_gaps = doFillGaps

    def stackSuggestBatchSize(self, file: InputFile, useGPU=True) -> int:
        return StackImages.suggestBatchSize(
            file.path,
            gpuInfo=self.app.gpuInfo,
            useGPU=useGPU,
            sourceCount=len(self.getInputFileList()),
        )

    stack_suggest_batch_size = stackSuggestBatchSize
