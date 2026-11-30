"""Real image reductions, sidecar persistence, and source lookup without ML models."""

import json
from concurrent.futures import CancelledError
from pathlib import Path
from support import IsolatedTestCase
from unittest.mock import patch
from types import SimpleNamespace

import cv2
import jsonpickle
import numpy as np

from startrails.app import App
from startrails.lib.file import (
    OP_FILL_GAPS,
    OP_FILL_GAPS_MASK,
    InputFile,
    OutputFile,
    filled_output,
    preferred_stacked_output,
)
from startrails.lib.util import Observable
from startrails.lib.startrails.source_map import locate_sources, output_sidecar, source_dtype, SourceMapError
from startrails.lib.startrails.source_map import save_source_map, signature, snapshot_sources
from startrails.lib.startrails.source_map import _LookupImageCache
from startrails.op.startrails.stack_images import StackImages
from startrails.ui.project import Project


class SourceMapTests(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.folder = self.root
        self.files = []
        cache = patch("startrails.lib.startrails.source_map._lookup_images", _LookupImageCache())
        cache.start()
        self.addCleanup(cache.stop)

    def input(self, pixels, name=None):
        path = self.folder / (name or f"input-{len(self.files)}.tif")
        path.parent.mkdir(parents=True, exist_ok=True)
        self.assertTrue(cv2.imwrite(str(path), pixels))
        file = InputFile(path.name, str(path))
        self.files.append(file)
        return file

    def stack(self, batch=2, **kwargs):
        output = OutputFile("stack.tif", str(self.folder / "stack.tif"), "Stacked")
        StackImages(False).stack(self.files, output, batchSize=batch, **kwargs)
        manifest = output_sidecar(output, "sourceMap")
        data = json.loads(manifest.read_text())
        owners = np.load(manifest.parent / data["array"], allow_pickle=False)
        return output, owners, data

    def app(self):
        app = App.__new__(App)
        app.project = Project(list(self.files), [], str(self.folder / "test.project.json"))
        app.stateFile = str(self.folder / "app.json")
        app.state = {}
        app.activeOperation = None
        app.gpuInfo = SimpleNamespace(get_gpu_present=lambda: False, getGpuPresent=lambda: False)
        return app

    def fill_with_fake(self, app, basis, mask=None):
        if mask is None:
            mask = np.zeros(cv2.imread(basis.path).shape, np.uint8)

        class FakeFill(Observable):
            @staticmethod
            def suggestOutFileName(directory, extension, mask_extension):
                return (
                    str(Path(directory) / "startrails-final.tif"),
                    str(Path(directory) / "startrails-final-mask.tif"),
                )

            def fillGaps(self, file, filled, output_mask, *, sky_mask=None):
                cv2.imwrite(filled.path, cv2.imread(file.path, cv2.IMREAD_UNCHANGED))
                cv2.imwrite(output_mask.path, mask)

            def shouldInterrupt(self):
                return False

        import startrails.app as app_module

        original = app_module.fgm
        app_module.fgm = SimpleNamespace(FillGaps=FakeFill)
        try:
            return app.doFillGaps(basis, lambda *args: None)
        finally:
            app_module.fgm = original

    def test_sky_mask_limits_streak_removal_and_optional_foreground_with_provenance(self):
        first = self.input(np.full((8, 8, 3), 100, np.uint16))
        second = self.input(np.full((8, 8, 3), 200, np.uint16))
        polygon = np.array([[0, 0], [3, 0], [3, 7], [0, 7]])
        first.streaksMasks = [polygon]
        second.streaksManualMasks = [polygon]
        sky = np.zeros((8, 8), np.float32)
        sky[:4] = 1
        sky[1, 1] = 0  # A foreground hole must survive a polygon spanning the horizon.
        for include in (True, False):
            with self.subTest(include_foreground=include):
                output, owners, data = self.stack(
                    applyMasks=True, sky_mask=sky, include_foreground=include,
                )
                expected = np.full((8, 8, 3), 200, np.uint16)
                expected[:4, :4] = 0
                expected[1, 1] = 200
                if not include:
                    expected[sky == 0] = 0
                np.testing.assert_array_equal(cv2.imread(output.path, cv2.IMREAD_UNCHANGED), expected)
                self.assertEqual(locate_sources(output, self.files, 6, 2).candidates, [second])
                if include:
                    self.assertEqual(locate_sources(output, self.files, 1, 6, radius=0).candidates, [second])
                else:
                    self.assertFalse(locate_sources(output, self.files, 1, 6, radius=0).candidates)

    def test_foreground_reference_replaces_ground_without_fade_and_preserves_source_lookup(self):
        first = self.input(np.full((8, 8, 3), 100, np.uint16))
        second = self.input(np.full((8, 8, 3), 200, np.uint16))
        reference = self.input(np.full((8, 8, 3), 700, np.uint16))
        reference.excludeFromStack = True
        app = self.app()
        sky = np.zeros((8, 8), np.float32)
        sky[:4] = 1
        sky[1, 1] = 0
        app.workflow.save_sky_mask(sky)
        app.project.include_foreground = False
        app.project.foreground_reference_id = reference.sourceId
        polygon = np.array([[0, 0], [2, 0], [2, 7], [0, 7]])
        first.streaksManualMasks = [polygon]
        second.streaksManualMasks = [polygon]
        reference.streaksManualMasks = [polygon]

        output = app.doStack(True, lambda *args: None, fade=True, fadeAmount=(1.0, 1.0), useGPU=False)
        # Fade makes both included frames contribute 100; the separate foreground remains unprocessed.
        expected = np.full((8, 8, 3), 100, np.uint16)
        expected[:4, :3] = 0
        expected[sky == 0] = 700
        np.testing.assert_array_equal(cv2.imread(output.path, cv2.IMREAD_UNCHANGED), expected)
        self.assertEqual(locate_sources(output, self.files, 1, 6, radius=0).candidates, [reference])
        self.assertEqual(locate_sources(output, self.files, 1, 1, radius=0).candidates, [reference])
        self.assertEqual(locate_sources(output, self.files, 6, 2, radius=0).candidates, [first])
        manifest = json.loads(output_sidecar(output, "sourceMap").read_text())
        self.assertEqual(manifest["settings"]["foreground_reference_id"], reference.sourceId)
        previous_bytes = Path(output.path).read_bytes()
        mismatched = self.input(np.zeros((7, 8, 3), np.uint16))
        app.project.rawInputFiles.append(mismatched)
        mismatched.excludeFromStack = True
        app.project.foreground_reference_id = mismatched.sourceId
        with self.assertRaisesRegex(ValueError, "dimensions"):
            app.doStack(False, lambda *args: None, useGPU=False)
        self.assertEqual(Path(output.path).read_bytes(), previous_bytes)

    def test_foreground_reference_is_visible_in_the_initial_buffer_and_every_batch_preview(self):
        frame = self.input(np.full((8, 8, 3), 100, np.uint16))
        reference = self.input(np.full((8, 8, 3), 700, np.uint16))
        sky = np.zeros((8, 8), np.float32)
        sky[:4] = 1
        previews = []
        operation = StackImages(False)
        operation.addObserver(
            lambda total, increment, count, done, data:
                previews.append((count, data)) if isinstance(data, np.ndarray) else None
        )
        output = OutputFile("stack.tif", str(self.root / "stack.tif"), "Stacked")
        operation.stack([frame], output, sky_mask=sky, include_foreground=False, foreground_reference=reference)
        self.assertEqual(previews[0][0], 0)
        np.testing.assert_array_equal(previews[0][1][:4], 0)
        for _, pixels in previews:
            np.testing.assert_array_equal(pixels[4:], 700)
        np.testing.assert_array_equal(previews[-1][1][:4], 100)

    def test_reference_swap_preserves_stacked_and_filled_sky_and_publishes_maps_atomically(self):
        self.input(np.full((8, 8, 3), 100, np.uint16))
        self.input(np.full((8, 8, 3), 200, np.uint16))
        reference = self.input(np.full((8, 8, 3), 700, np.uint16))
        replacement = self.input(np.full((8, 8, 3), 900, np.uint16))
        reference.excludeFromStack = replacement.excludeFromStack = True
        app = self.app()
        sky = np.zeros((8, 8), np.float32)
        sky[:4] = 1
        sky[1, 1] = 0
        app.workflow.save_sky_mask(sky)
        app.project.include_foreground = False
        app.project.foreground_reference_id = reference.sourceId
        stack = app.doStack(False, lambda *args: None, useGPU=False)
        gap_mask = np.zeros((8, 8, 3), np.uint8)
        gap_mask[sky > 0] = 255
        filled = self.fill_with_fake(app, stack, gap_mask)
        filled_pixels = cv2.imread(filled.path, cv2.IMREAD_UNCHANGED)
        filled_pixels[sky > 0] = 333  # Distinguish the completed gap-filled sky from its original stack.
        self.assertTrue(cv2.imwrite(filled.path, filled_pixels))
        records = list(app.getOutputFileList())
        mask_path = output_sidecar(filled, "gapMask")
        old_mask = mask_path.read_bytes()
        app.project.foreground_reference_id = replacement.sourceId
        with patch.object(StackImages, "stack", side_effect=AssertionError("Sky must not be restacked")):
            self.assertIs(app.workflow.do_replace_foreground(), stack)
        self.assertEqual(app.getOutputFileList(), records)
        stack_pixels = cv2.imread(stack.path, cv2.IMREAD_UNCHANGED)
        updated_filled = cv2.imread(filled.path, cv2.IMREAD_UNCHANGED)
        np.testing.assert_array_equal(stack_pixels[sky > 0], 200)
        np.testing.assert_array_equal(updated_filled[sky > 0], 333)
        np.testing.assert_array_equal(stack_pixels[sky == 0], 900)
        np.testing.assert_array_equal(updated_filled[sky == 0], 900)
        self.assertEqual(mask_path.read_bytes(), old_mask)
        self.assertEqual(locate_sources(stack, self.files, 1, 6, radius=0).candidates, [replacement])
        self.assertEqual(locate_sources(filled, self.files, 1, 6, radius=0).candidates, [replacement])

        # Failure after staging the new stack must preserve both images and the old source map.
        manifest_path = output_sidecar(stack, "sourceMap")
        manifest = json.loads(manifest_path.read_text())
        paths = [Path(stack.path), Path(filled.path), manifest_path, manifest_path.parent / manifest["array"]]
        before = {path: path.read_bytes() for path in paths}
        basis_signature = filled.source_stack_signature
        from startrails.op.startrails import stack_images
        real_write = stack_images.imwrite
        written = 0

        def fail_on_filled_image(*args, **kwargs):
            nonlocal written
            written += 1
            if written == 2:
                raise OSError("disk full")
            return real_write(*args, **kwargs)

        app.project.foreground_reference_id = reference.sourceId
        with patch.object(stack_images, "imwrite", side_effect=fail_on_filled_image):
            with self.assertRaisesRegex(OSError, "disk full"):
                app.workflow.do_replace_foreground()
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content)
        self.assertEqual(filled.source_stack_signature, basis_signature)

        def cancel_after_staging(total, increment, count, done, data):
            if count:
                app.activeOperation.requestInterrupt()

        with self.assertRaises(CancelledError):
            app.workflow.do_replace_foreground(cancel_after_staging)
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content)
        app.project.foreground_reference_id = None
        app.workflow.do_replace_foreground()
        np.testing.assert_array_equal(cv2.imread(stack.path, cv2.IMREAD_UNCHANGED)[sky == 0], 0)
        np.testing.assert_array_equal(cv2.imread(filled.path, cv2.IMREAD_UNCHANGED)[sky > 0], 333)
        self.assertFalse(locate_sources(filled, self.files, 1, 6, radius=0).candidates)

    def test_channel_winners_equal_stack_and_are_batch_order_independent(self):
        rng = np.random.default_rng(17)
        images = [rng.integers(0, 65535, (18, 24, 3), dtype=np.uint16) for _ in range(7)]
        # Explicit ties and no-contribution pixels.
        for image in images:
            image[0, 0] = 400
            image[0, 1] = 0
            self.input(image)
        expected = np.max(images, axis=0)
        ids = np.argmax(images, axis=0).astype(np.uint16)
        ids[expected == 0] = 65535
        for batch in (1, 3, 20):
            with (
                self.subTest(batch=batch),
                patch("startrails.op.startrails.stack_images.as_completed", side_effect=lambda futures: reversed(list(futures))),
            ):
                output, owners, _ = self.stack(batch=batch)
            np.testing.assert_array_equal(cv2.imread(output.path, -1), expected)
            np.testing.assert_array_equal(owners, ids)

    def test_masks_fade_and_black_pixels_match_preprocessed_inputs(self):
        first = self.input(np.full((12, 12, 3), 200, np.uint8))
        self.input(np.full((12, 12, 3), 70, np.uint8))
        first.streaksManualMasks = [np.array([[0, 0], [5, 0], [5, 5], [0, 5]])]
        output, owners, data = self.stack(applyMasks=True, fade=True, fadeGradient=[0.5, 1])
        self.assertEqual(owners[2, 2].tolist(), [1, 1, 1])
        self.assertEqual(owners[8, 8].tolist(), [0, 0, 0])
        self.assertEqual(cv2.imread(output.path)[8, 8].tolist(), [100, 100, 100])
        self.assertEqual(data["settings"]["fade_gradient"], [0.5, 1])
        # Future corrections do not rewrite the old stack's attribution.
        first.streaksManualMasks.clear()
        first.excludeFromStack = True
        self.assertIs(locate_sources(output, self.files[::-1], 8, 8).candidates[0], first)

    def test_project_reopens_without_decoding_any_input_for_lookup(self):
        self.input(np.zeros((16, 16, 3), np.uint8))
        pixels = np.zeros((16, 16, 3), np.uint8)
        pixels[8, :, :] = 200
        winner = self.input(pixels)
        app = self.app()
        output = app.doStack(False, lambda *args: None, useGPU=False)
        self.assertIsNotNone(output.sourceMap)
        app.toggleExcludeFromStack(winner)
        restored = self.app()
        restored.loadProject(app.project.projectFile)
        basis = restored.project.outputFiles[0]
        read = cv2.imread
        calls = []

        def record(path, *args, **kwargs):
            calls.append(path)
            return read(path, *args, **kwargs)

        with patch("startrails.lib.startrails.source_map.cv2.imread", side_effect=record):
            result = restored.locateSources(6, 8, basis)
        self.assertEqual(result.candidates[0].sourceId, winner.sourceId)
        self.assertTrue(result.candidates[0].excludeFromStack)
        self.assertEqual(calls, [str(Path(output.path).resolve())])

    def test_distinct_paths_and_ids_for_duplicate_basenames(self):
        self.input(np.full((4, 4, 3), 10, np.uint8), "one/image.tif")
        second = self.input(np.full((4, 4, 3), 200, np.uint8), "two/image.tif")
        output, _, _ = self.stack()
        self.assertIs(locate_sources(output, self.files, 1, 1).candidates[0], second)
        self.assertNotEqual(self.files[0].sourceId, second.sourceId)

    def test_repeated_lookup_reuses_image_and_still_checks_sources(self):
        first = self.input(np.full((16, 16, 3), 200, np.uint16))
        output, _, _ = self.stack()
        with patch("startrails.lib.startrails.source_map.cv2.imread", wraps=cv2.imread) as read:
            for x, y in ((1, 1), (8, 8), (15, 15)):
                self.assertEqual(locate_sources(output, self.files, x, y).candidates, [first])
            Path(first.path).unlink()
            self.assertFalse(locate_sources(output, self.files, 8, 8).candidates)
        self.assertEqual(read.call_count, 1)

    def test_cached_gap_mask_is_refreshed_when_replaced(self):
        self.input(np.full((16, 16, 3), 200, np.uint8))
        output, _, _ = self.stack()
        output.operation = OP_FILL_GAPS
        output.sourceStack = Path(output.path).name
        output.source_stack_signature = signature(output.path)
        output.gapMask = "mask.tif"
        mask_path = self.folder / output.gapMask
        cv2.imwrite(str(mask_path), np.zeros((16, 16), np.uint8))
        with patch("startrails.lib.startrails.source_map.cv2.imread", wraps=cv2.imread) as read:
            for _ in range(2):
                result = locate_sources(output, self.files, 8, 8)
                self.assertEqual(result.candidates, self.files)
                self.assertNotIn("generated", result.message)
            self.assertEqual(read.call_count, 2)
            # Changing dimensions/channel count also guarantees a new file size.
            cv2.imwrite(str(mask_path), np.full((16, 16, 3), 255, np.uint16))
            result = locate_sources(output, self.files, 8, 8)
            self.assertFalse(result.candidates)
            self.assertIn("generated", result.message)
            self.assertEqual(read.call_count, 3)
            mask_path.unlink()
            with self.assertRaisesRegex(SourceMapError, "gap-fill mask"):
                locate_sources(output, self.files, 8, 8)

    def test_decoded_cache_evicts_images_to_stay_within_memory_budget(self):
        first = self.input(np.full((6, 6, 3), 20, np.uint8))
        second = self.input(np.full((6, 6, 3), 40, np.uint8))
        cache = _LookupImageCache(max_bytes=6 * 6 * 3)
        with patch("startrails.lib.startrails.source_map._lookup_images", cache):
            output, _, _ = self.stack()
            self.assertEqual(locate_sources(output, self.files, 2, 2).candidates, [second])
            # A different stack evicts the first; revisiting must safely reload it.
            other = OutputFile("other.tif", str(self.folder / "other.tif"), "Stacked")
            StackImages(False).stack([first], other)
            self.assertEqual(locate_sources(other, self.files, 2, 2).candidates, [first])
            with patch("startrails.lib.startrails.source_map.cv2.imread", wraps=cv2.imread) as read:
                self.assertEqual(locate_sources(output, self.files, 2, 2).candidates, [second])
                self.assertEqual(read.call_count, 1)

    def test_grayscale_and_no_source(self):
        self.input(np.zeros((6, 6), np.uint16))
        output, owners, _ = self.stack()
        self.assertTrue(np.all(owners == 65535))
        self.assertFalse(locate_sources(output, self.files, 2, 2).candidates)
        self.assertEqual(source_dtype(65535), np.uint16)
        self.assertEqual(source_dtype(65536), np.uint32)

    def test_invalid_clicks_and_legacy_output(self):
        self.input(np.full((6, 6, 3), 200, np.uint8))
        output, _, _ = self.stack()
        manifest_name = output.sourceMap
        for point in ((-1, 0), (6, 0), (0, 6)):
            self.assertFalse(locate_sources(output, self.files, *point).candidates)
        output.sourceMap = None
        with self.assertRaisesRegex(SourceMapError, "Build a new stack"):
            locate_sources(output, self.files, 2, 2)
        # Old project records initialize the newly added attributes on load.
        del output.sourceMap
        restored = jsonpickle.decode(jsonpickle.encode(output))
        self.assertIsNone(restored.sourceMap)
        # A held legacy fill without a producing-basis fingerprint cannot be verified.
        output.sourceMap = manifest_name
        output.operation = OP_FILL_GAPS
        output.sourceStack = Path(output.path).name
        del output.source_stack_signature
        legacy_fill = jsonpickle.decode(jsonpickle.encode(output))
        self.assertIsNone(legacy_fill.source_stack_signature)
        with self.assertRaisesRegex(SourceMapError, "Fill gaps again"):
            locate_sources(legacy_fill, self.files, 2, 2)

    def test_cancelled_and_failed_stack_preserve_previous_record_and_files(self):
        for i in range(4):
            self.input(np.full((6, 6, 3), 80 + i, np.uint8))
        app = self.app()
        record = app.doStack(False, lambda *args: None, useGPU=False)
        self.assertIs(app.getOutputFileList()[0], record)

        manifest_path = output_sidecar(record, "sourceMap")
        data = json.loads(manifest_path.read_text())
        array_path = manifest_path.parent / data["array"]
        expected_image = Path(record.path).read_bytes()
        expected_array = array_path.read_bytes()
        expected_manifest = manifest_path.read_bytes()
        expected_metadata = (record.sourceMap, record.sourceStack, record.gapMask)
        previous_candidates = app.locateSources(2, 2, record).candidates
        self.assertTrue(previous_candidates)

        def cancel(total, increment, count, done, data):
            if increment:
                app.activeOperation.requestInterrupt()

        with self.assertRaises(CancelledError):
            app.doStack(False, cancel, useGPU=False)

        with patch("startrails.op.startrails.stack_images.imwrite", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                app.doStack(False, lambda *args: None, useGPU=False)

        self.assertEqual(app.getOutputFileList(), [record])
        self.assertIs(app.getOutputFileList()[0], record)
        self.assertEqual(Path(record.path).read_bytes(), expected_image)
        self.assertEqual(array_path.read_bytes(), expected_array)
        self.assertEqual(manifest_path.read_bytes(), expected_manifest)
        self.assertEqual(
            (record.sourceMap, record.sourceStack, record.gapMask), expected_metadata
        )
        self.assertEqual(app.locateSources(2, 2, record).candidates, previous_candidates)

    def test_restack_invalidates_dependent_fill_and_rejects_stale_held_record(self):
        low = self.input(np.full((6, 6, 3), 60, np.uint8))
        high = self.input(np.full((6, 6, 3), 120, np.uint8))
        app = self.app()
        basis = app.doStack(False, lambda *args: None, useGPU=False)
        filled = self.fill_with_fake(app, basis)
        mask_record = next(
            record for record in app.getOutputFileList()
            if record.operation == OP_FILL_GAPS_MASK
        )
        self.assertTrue(filled.sourceStack)
        self.assertEqual(filled.sourceStack, mask_record.sourceStack)
        self.assertIsNotNone(filled.source_stack_signature)
        self.assertIs(filled_output(app.getOutputFileList()), filled)
        self.assertIs(app.locateSources(2, 2, filled).candidates[0], high)
        image_bytes = Path(filled.path).read_bytes()
        mask_bytes = Path(mask_record.path).read_bytes()

        # A failed restack leaves the prior fill advertised and usable.
        with patch("startrails.op.startrails.stack_images.imwrite", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                app.doStack(False, lambda *args: None, useGPU=False)
        self.assertIs(filled_output(app.getOutputFileList()), filled)
        self.assertIs(app.locateSources(2, 2, filled).candidates[0], high)

        # A successful restack with a new winner invalidates the dependent records.
        self.assertTrue(cv2.imwrite(low.path, np.full((6, 6, 3), 200, np.uint8)))
        restacked = app.doStack(False, lambda *args: None, useGPU=False)
        self.assertIs(restacked, basis)
        self.assertIsNone(filled_output(app.getOutputFileList()))
        self.assertFalse(
            any(
                record.operation in (OP_FILL_GAPS, OP_FILL_GAPS_MASK)
                for record in app.getOutputFileList()
            )
        )
        self.assertEqual(Path(filled.path).read_bytes(), image_bytes)
        self.assertEqual(Path(mask_record.path).read_bytes(), mask_bytes)
        with self.assertRaisesRegex(SourceMapError, "changed since this gap-filled image"):
            app.locateSources(2, 2, filled)
        self.assertIs(app.locateSources(2, 2, restacked).candidates[0], low)

    def test_fill_records_keep_basis_even_without_a_source_map(self):
        self.input(np.full((6, 6, 3), 90, np.uint8))
        app = self.app()
        basis = app.doStack(False, lambda *args: None, useGPU=False)
        basis.sourceMap = None
        filled = self.fill_with_fake(app, basis)
        mask_record = next(
            record for record in app.getOutputFileList()
            if record.operation == OP_FILL_GAPS_MASK
        )
        self.assertIsNone(filled.sourceMap)
        self.assertTrue(filled.sourceStack)
        self.assertEqual(filled.sourceStack, mask_record.sourceStack)
        self.assertIsNotNone(filled.source_stack_signature)
        self.assertEqual(filled.source_stack_signature, mask_record.source_stack_signature)

    def test_new_preferred_stack_does_not_advertise_another_basis_fill(self):
        self.input(np.full((6, 6, 3), 90, np.uint8))
        app = self.app()
        keep = app.doStack(False, lambda *args: None, useGPU=False)
        keep_fill = self.fill_with_fake(app, keep)
        keep_bytes = Path(keep_fill.path).read_bytes()

        removed = app.doStack(True, lambda *args: None, useGPU=False)
        self.assertIs(preferred_stacked_output(app.getOutputFileList()), removed)
        self.assertIsNone(filled_output(app.getOutputFileList()))
        self.assertIn(keep_fill, app.getOutputFileList())
        self.assertEqual(Path(keep_fill.path).read_bytes(), keep_bytes)

        # Filling the new preferred stack reuses the canonical fill role.
        removed_fill = self.fill_with_fake(app, removed)
        removed_bytes = Path(removed_fill.path).read_bytes()
        self.assertEqual(Path(output_sidecar(removed_fill, "sourceStack")).resolve(), Path(removed.path).resolve())
        self.assertIs(filled_output(app.getOutputFileList()), removed_fill)

        # Restacking the non-preferred Keep must preserve the Removed fill.
        app.doStack(False, lambda *args: None, useGPU=False)
        self.assertIs(filled_output(app.getOutputFileList()), removed_fill)
        self.assertEqual(Path(removed_fill.path).read_bytes(), removed_bytes)
        self.assertIs(app.locateSources(2, 2, removed_fill).candidates[0], self.files[0])

    def test_standalone_source_map_writer_attaches_sidecars_after_success(self):
        source = self.input(np.full((4, 4, 3), 200, np.uint8))
        output = OutputFile("standalone.tif", str(self.folder / "standalone.tif"), "Stacked")
        self.assertTrue(cv2.imwrite(output.path, cv2.imread(source.path)))
        save_source_map(
            output, np.zeros((4, 4, 3), np.uint16),
            snapshot_sources(self.files, output), {"tie_break": "test"},
        )
        self.assertEqual(output.sourceMap, "standalone.tif.sources.json")
        self.assertEqual(locate_sources(output, self.files, 1, 1).candidates, [source])

    def test_missing_changed_sources_and_changed_stack(self):
        first = self.input(np.full((6, 6, 3), 200, np.uint8))
        output, _, _ = self.stack()
        result = locate_sources(output, [], 2, 2)
        self.assertFalse(result.candidates)
        self.assertIn("no longer in this project", result.message)
        Path(first.path).unlink()
        self.assertFalse(locate_sources(output, self.files, 2, 2).candidates)
        Path(output.path).write_bytes(b"replaced")
        with self.assertRaisesRegex(SourceMapError, "stacked image has changed"):
            locate_sources(output, self.files, 2, 2)

    def test_missing_or_corrupt_sidecar_is_actionable(self):
        self.input(np.full((6, 6, 3), 200, np.uint8))
        output, _, data = self.stack()
        array = output_sidecar(output, "sourceMap").parent / data["array"]
        array.write_bytes(b"not a numpy array")
        with self.assertRaisesRegex(SourceMapError, "sidecar"):
            locate_sources(output, self.files, 2, 2)
        array.unlink()
        with self.assertRaises(SourceMapError):
            locate_sources(output, self.files, 2, 2)

    def test_fill_output_links_original_map_and_excludes_generated_pixels(self):
        self.input(np.full((16, 16, 3), 90, np.uint8))
        app = self.app()
        basis = app.doStack(False, lambda *args: None, useGPU=False)
        mask = np.zeros((16, 16, 3), np.uint8)
        mask[7:10, 7:10] = 255
        filled = self.fill_with_fake(app, basis, mask)
        self.assertEqual(output_sidecar(filled, "sourceMap"), output_sidecar(basis, "sourceMap"))
        result = app.locateSources(8, 8, filled)
        self.assertIn("generated by gap filling", result.message)
        self.assertEqual(result.candidates, self.files)
        restored = jsonpickle.decode(jsonpickle.encode(filled))
        self.assertEqual(locate_sources(restored, self.files, 2, 2).candidates, self.files)

    def test_keep_and_remove_stacks_have_separate_maps_and_restack_overwrites(self):
        self.input(np.full((6, 6, 3), 200, np.uint8))
        app = self.app()
        kept = app.doStack(False, lambda *args: None, useGPU=False)
        removed = app.doStack(True, lambda *args: None, useGPU=False)
        self.assertNotEqual(kept.path, removed.path)
        self.assertNotEqual(kept.sourceMap, removed.sourceMap)
        self.assertEqual(app.locateSources(2, 2, kept).candidates, self.files)
        self.assertEqual(app.locateSources(2, 2, removed).candidates, self.files)
        restacked = app.doStack(False, lambda *args: None, useGPU=False)
        self.assertIs(restacked, kept)
        self.assertEqual(app.locateSources(2, 2, restacked).candidates, self.files)
        self.assertEqual(len(app.getOutputFileList()), 2)
