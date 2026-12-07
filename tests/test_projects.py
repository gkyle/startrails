"""Persistence, migration, configuration ownership, and cache invalidation."""

from pathlib import Path

import cv2
import jsonpickle
import numpy as np

from support import IsolatedTestCase
from startrails.app import App
from startrails.lib.project_startrails import Project
from startrails.lib.project_denoise import DenoiseProject
from startrails.lib.denoise.stacking.horizon_compositor import HorizonCompositor
from startrails.op.denoise.compose_horizon import ComposeHorizon
from startrails.lib.file import (
    OP_FILL_GAPS,
    OP_FILL_GAPS_MASK,
    OP_STACKED_KEEP,
    OP_STACKED_REMOVE,
    InputFile,
    OutputFile,
    filled_output,
    preferred_stacked_output,
)
from startrails.op.denoise.align_stars import AlignStars
from startrails.op.denoise.refine_mask import RefineMask


class ProjectTests(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.project = DenoiseProject(str(self.root / "first.proj_denoise"))
        self.app = self.make_app(self.project)

    def test_legacy_v4_model_selection_preserves_large_detector(self):
        project = Project()
        project.streaks_model = "v4"
        restored = jsonpickle.decode(jsonpickle.encode(project), on_missing="error")
        restored.normalize_loaded_state()
        self.assertEqual(restored.streaks_model, "v4L")

    def test_session_cancellation_survives_starting_the_next_stage(self):
        output = self.root / "cancelled-mask.png"
        with self.app.workflow.operation_session():
            first = self.app.workflow._new_operation(AlignStars)
            first.startJob(1)
            first.requestInterrupt()
            second = self.app.workflow._new_operation(RefineMask)
            result = second.refine(
                np.zeros((8, 8, 3), np.float32),
                np.ones((8, 8), np.float32),
                search_radius=3,
                erosion_pixels=0,
                foliage_protection=False,
                export_path=output,
            )
        self.assertIsNone(result)
        self.assertFalse(output.exists())

    def test_startrail_sorting_uses_timestamps_across_camera_counter_rollover(self):
        app = self.make_app()
        earlier = InputFile("DSC09999.JPG", "DSC09999.JPG", timestamp=1000)
        later = InputFile("DSC00001.JPG", "DSC00001.JPG", timestamp=2000)
        app.project.rawInputFiles = [later, earlier]
        app.sortInputFiles(sortBy="date", sortOrder="asc")
        self.assertEqual(app.project.rawInputFiles, [earlier, later])
        app.sortInputFiles(sortBy="name", sortOrder="asc")
        self.assertEqual(app.project.rawInputFiles, [later, earlier])

    def test_middle_foreground_sort_and_remove_invalidate_completed_stacks(self):
        app = self.make_app()
        frames = [
            InputFile("a.jpg", "a.jpg", timestamp=1),
            InputFile("b.jpg", "b.jpg", timestamp=2),
            InputFile("c.jpg", "c.jpg", timestamp=3),
            InputFile("d.jpg", "d.jpg", timestamp=4),
        ]
        app.project.rawInputFiles = list(frames)
        app.project.sky_mask_path = "mask.png"
        app.project.include_foreground = False
        app.project.outputFiles = [OutputFile("stack.tif", "stack.tif", "Stacked")]

        app.sortInputFiles(sortBy="name", sortOrder="desc")

        self.assertEqual(app.project.outputFiles, [])
        self.assertEqual(app.project.processing_revision, 1)

        app.project.outputFiles = [OutputFile("stack.tif", "stack.tif", "Stacked")]
        app.removeInputFile(app.project.get_foreground_reference())

        self.assertEqual(app.project.outputFiles, [])
        self.assertEqual(app.project.processing_revision, 2)

    def test_explicit_zero_and_disabled_settings_survive_reload_and_processing(self):
        self.project.horizon_blend_percent = 0
        self.project.denoise_horizon_band = False
        self.project.use_gpu = False
        self.project.sigma_clip_threshold = 2.3
        self.app.saveProject()
        self.app.loadProject(self.project.project_file)
        config = self.app.project.to_denoise_config()
        self.assertEqual(config.horizon_blend_percent, 0)
        self.assertFalse(config.denoise_horizon_band)
        self.assertFalse(config.use_gpu)
        self.assertEqual(config.sigma_clip_threshold, 2.3)
        sky = np.full((12, 12, 3), 0.8, np.float32)
        ground = np.full_like(sky, 0.2)
        mask = np.ones(sky.shape[:2], np.float32)
        compositor = HorizonCompositor(sky, ground, mask, mask, feather_radius=0)
        result, path = ComposeHorizon().compose(compositor, config, write_output=False)
        np.testing.assert_allclose(result, sky, atol=1e-7, rtol=0)
        self.assertIsNone(path)

    def test_legacy_ui_project_deserialization(self):
        legacy_json = """{
            "py/object": "startrails.ui.project.Project",
            "py/state": {
                "rawInputFiles": [],
                "outputFiles": [],
                "selected": null,
                "operations": {},
                "projectFile": "projects/test.project.json"
            }
        }"""
        decoded = jsonpickle.decode(legacy_json)
        self.assertIsInstance(decoded, Project)
        self.assertEqual(decoded.projectFile, "projects/test.project.json")

    def test_project_type_detection(self):
        from startrails.lib.project_type import (
            detect_project_type,
            detect_project_type_from_path,
            UnsupportedProjectError,
            InvalidProjectError,
            TYPE_STARTRAILS,
            TYPE_DENOISE,
        )

        # Extension checks
        self.assertEqual(detect_project_type_from_path("foo.proj_startrails"), TYPE_STARTRAILS)
        self.assertEqual(detect_project_type_from_path("foo.project.json"), TYPE_STARTRAILS)
        self.assertEqual(detect_project_type_from_path("foo.proj_denoise"), TYPE_DENOISE)
        with self.assertRaises(UnsupportedProjectError):
            detect_project_type_from_path("foo.xml")

        # Object checks
        p_st = Project()
        p_dn = DenoiseProject()
        self.assertEqual(detect_project_type(p_st), TYPE_STARTRAILS)
        self.assertEqual(detect_project_type(p_dn), TYPE_DENOISE)

        # File content checks
        f_st = self.root / "shoot.proj_startrails"
        f_st.write_text(jsonpickle.encode(p_st))
        self.assertEqual(detect_project_type(f_st), TYPE_STARTRAILS)

        f_dn = self.root / "stars.proj_denoise"
        f_dn.write_text(jsonpickle.encode(p_dn))
        self.assertEqual(detect_project_type(f_dn), TYPE_DENOISE)

        # XML file rejection
        f_xml = self.root / "legacy_pyquator.xml"
        f_xml.write_text('<?xml version="1.0"?><project name="test"></project>')
        with self.assertRaises(UnsupportedProjectError):
            detect_project_type(f_xml)

        # Corrupt JSON rejection
        f_bad = self.root / "corrupt.json"
        f_bad.write_text("NOT VALID JSON {{{")
        with self.assertRaises(InvalidProjectError):
            detect_project_type(f_bad)

    def test_output_directory_resolver(self):
        from startrails.lib.project_type import get_project_output_dir

        # 1. Legacy project.json -> name.project
        legacy_file = self.root / "borrego.project.json"
        self.assertEqual(get_project_output_dir(legacy_file), self.root / "borrego.project")

        # 2. Fresh proj_startrails -> name
        st_file = self.root / "borrego.proj_startrails"
        self.assertEqual(get_project_output_dir(st_file), self.root / "borrego")

        # 3. Existing legacy directory next to proj_startrails -> preserves legacy dir
        legacy_dir = self.root / "borrego.project"
        legacy_dir.mkdir()
        self.assertEqual(get_project_output_dir(st_file), legacy_dir)

        # 4. Fresh proj_denoise -> name.denoise (prevents collisions with startrails projects)
        dn_file = self.root / "night_sky.proj_denoise"
        self.assertEqual(get_project_output_dir(dn_file), self.root / "night_sky.denoise")

        # 5. Method calls on project objects
        p_st = Project(projectFile=str(st_file))
        self.assertEqual(p_st.get_output_dir(), legacy_dir)

        p_dn = DenoiseProject(projectFile=str(dn_file))
        self.assertEqual(p_dn.get_output_dir(), self.root / "night_sky.denoise")

        # 6. Verify identical basenames do NOT collide
        st_same_base = self.root / "desert.proj_startrails"
        dn_same_base = self.root / "desert.proj_denoise"
        st_out = get_project_output_dir(st_same_base)
        dn_out = get_project_output_dir(dn_same_base)
        self.assertEqual(st_out, self.root / "desert")
        self.assertEqual(dn_out, self.root / "desert.denoise")
        self.assertNotEqual(st_out, dn_out)

        for extension, output_name in (
            (".PROJ_DENOISE", "NightSky.denoise"),
            (".PrOj_StArTrAiLs", "NightSky"),
            (".PROJECT.JSON", "NightSky.PROJECT"),
            (".JSON", "NightSky"),
        ):
            with self.subTest(extension=extension):
                self.assertEqual(
                    get_project_output_dir(self.root / f"NightSky{extension}"),
                    self.root / output_name,
                )
        for extension, legacy_name in (
            (".PROJ_DENOISE", "NightSky.denoise.project"),
            (".PROJ_STARTRAILS", "NightSky.project"),
        ):
            with self.subTest(legacy=extension):
                legacy_path = self.root / legacy_name
                legacy_path.mkdir()
                self.assertEqual(get_project_output_dir(self.root / f"NightSky{extension}"), legacy_path)

    def test_load_project_authoritative_path_and_no_overwrite_on_error(self):
        from startrails.lib.project_type import UnsupportedProjectError, InvalidProjectError

        app = App.__new__(App)
        app.activeOperation = None
        app.state = {}
        app.stateFile = str(self.root / "app.json")

        orig_file = self.root / "original.proj_startrails"
        orig_proj = Project(projectFile=str(orig_file))
        orig_file.write_text(jsonpickle.encode(orig_proj, indent=2))

        # Copy to copy.proj_startrails (it still has projectFile pointing to original)
        copy_file = self.root / "copy.proj_startrails"
        copy_file.write_text(orig_file.read_text())

        # Load copy_file
        app.loadProject(str(copy_file))
        # The chosen Open path MUST be authoritative
        self.assertEqual(app.project.projectFile, str(copy_file))

        # Modify and save
        app.project.sortBy = "name"
        app.saveProject()

        # Original file should NOT have been modified
        reloaded_orig = jsonpickle.decode(orig_file.read_text())
        self.assertEqual(reloaded_orig.sortBy, "date")

        # Copy file SHOULD have been updated
        reloaded_copy = jsonpickle.decode(copy_file.read_text())
        self.assertEqual(reloaded_copy.sortBy, "name")

        # Error handling: unsupported XML must not modify file or active project
        xml_file = self.root / "unsupported.xml"
        xml_content = '<?xml version="1.0"?><project></project>'
        xml_file.write_text(xml_content)

        active_before = app.project
        with self.assertRaises(UnsupportedProjectError):
            app.loadProject(str(xml_file))

        self.assertIs(app.project, active_before)
        self.assertEqual(xml_file.read_text(), xml_content)

        # Error handling: corrupt JSON must not modify file or active project
        corrupt_file = self.root / "corrupt.proj_startrails"
        corrupt_content = "INVALID { JSON"
        corrupt_file.write_text(corrupt_content)

        with self.assertRaises(InvalidProjectError):
            app.loadProject(str(corrupt_file))

        self.assertIs(app.project, active_before)
        self.assertEqual(corrupt_file.read_text(), corrupt_content)

    def test_default_reference_tracks_middle_and_preserves_manual_choice(self):
        paths = [str(self.root / f"star{i}.tif") for i in range(7)]
        workflow = self.app.workflow
        workflow.add_star_files(paths[:4])
        self.assertIs(workflow.get_reference_file(), self.project.star_files[2])
        self.assertIsNone(self.project.reference_file)
        self.assertEqual([f.is_reference for f in self.project.star_files], [False, False, True, False])
        self.project.mask_invalidated = False
        self.project.has_manual_sky_corrections = True
        workflow.add_star_files(paths[4:7])
        self.assertIs(workflow.get_reference_file(), self.project.star_files[3])
        self.assertTrue(self.project.mask_invalidated)
        self.assertFalse(self.project.has_manual_sky_corrections)
        selected = self.project.star_files[0]
        workflow.set_reference_file(selected)
        self.project.mask_invalidated = False
        workflow.add_star_files([str(self.root / "another.tif")])
        self.assertIs(workflow.get_reference_file(), selected)
        self.assertFalse(self.project.mask_invalidated)
        workflow.remove_star_file(selected)
        self.assertIs(workflow.get_reference_file(), self.project.star_files[3])
        self.assertTrue(self.project.mask_invalidated)
        workflow.add_star_files(paths[:5], clear=True)
        self.assertIs(workflow.get_reference_file(), self.project.star_files[2])
        import jsonpickle

        restored = jsonpickle.decode(jsonpickle.encode(self.project))
        self.assertIs(restored.get_reference_file(), restored.star_files[2])
        self.assertEqual(restored.to_denoise_config().base_image, Path(paths[2]))

    def test_manually_choosing_the_automatic_middle_pins_it(self):
        paths = [str(self.root / f"star{i}.tif") for i in range(5)]
        self.app.workflow.add_star_files(paths[:3])
        middle = self.project.star_files[1]
        self.assertIs(self.project.get_reference_file(), middle)
        self.project.mask_invalidated = False
        self.app.workflow.set_reference_file(middle)
        self.assertIs(self.project.reference_file, middle)
        self.assertFalse(self.project.mask_invalidated)
        self.app.workflow.add_star_files(paths[3:])
        self.assertIs(self.project.get_reference_file(), middle)
        self.assertFalse(self.project.mask_invalidated)

    def test_reference_and_dark_changes_invalidate_transforms(self):
        self.app.workflow.add_star_files(["first.tif", "second.tif"])
        self.project.homographies = {"first.tif": np.eye(3)}
        self.app.workflow.set_reference_file(self.project.star_files[0])
        self.assertEqual(self.project.homographies, {})
        self.assertTrue(self.project.mask_invalidated)
        self.project.homographies = {"second.tif": np.eye(3)}
        self.app.workflow.add_noise_files(["dark.tif"])
        self.assertEqual(self.project.homographies, {})

    def test_changed_inputs_and_sidecars_reject_cached_stacks(self):
        source = self.root / "source.tif"
        source.write_bytes(b"source")
        self.app.workflow.add_star_files([str(source)])
        for name in ("sky_stack_path", "ground_stack_path"):
            path = self.root / (name + ".tif")
            path.write_bytes(b"stack")
            setattr(self.project, name, str(path))
        self.project.record_stacks()
        self.assertTrue(self.project.stacks_are_current())
        Path(self.project.sky_stack_path).write_bytes(b"changed stack")
        self.assertFalse(self.project.stacks_are_current())
        self.project.record_stacks()
        source.write_bytes(b"changed source")
        self.assertFalse(self.project.stacks_are_current())

    def test_config_does_not_share_mutable_transform_arrays(self):
        self.project.homographies = {"first.tif": np.eye(3)}
        config = self.project.to_denoise_config()
        config.homographies[Path("first.tif").resolve()][0, 0] = 2
        self.assertEqual(self.project.homographies["first.tif"][0, 0], 1)

    def test_copy_rebases_writable_artifacts_and_keeps_imported_mask(self):
        original_dir = self.project.get_output_dir()
        self.project.sky_stack_path = str(original_dir / "sky_stack.tif")
        self.project.output_path = str(original_dir / "first.tif")
        imported = self.root / "imported.png"
        imported.write_bytes(b"mask")
        self.project.mask_path = str(imported)
        self.project.relocate(str(self.root / "copy.proj_denoise"))
        config = self.project.to_denoise_config()
        self.assertEqual(config.sky_stack_path.parent, self.project.get_output_dir())
        self.assertEqual(config.output_path.parent, self.project.get_output_dir())
        self.assertEqual(config.mask_path, imported)

    def test_legacy_median_projects_preserve_the_previous_mean_algorithm(self):
        import jsonpickle

        self.project.stack_method = "median"
        restored = jsonpickle.decode(jsonpickle.encode(self.project))
        self.assertEqual(restored.stack_method, "mean")

    def test_missing_mask_is_actionable_instead_of_full_sky(self):
        self.project.mask_path = str(self.root / "missing.png")
        with self.assertRaisesRegex(FileNotFoundError, "Sky mask is missing"):
            self.app.workflow.get_config()

    def test_legacy_stacked_roundtrip_prefers_existing_canonical_keep(self):
        legacy_path = self.root / "legacy-stacked.tif"
        keep_path = self.root / "startrails-stacked-keep.tif"
        legacy_path.write_bytes(b"legacy")
        keep_path.write_bytes(b"keep")
        legacy = OutputFile(legacy_path.name, str(legacy_path), OP_STACKED_REMOVE, mtime=200)
        keep = OutputFile(keep_path.name, str(keep_path), OP_STACKED_KEEP, mtime=100)
        del legacy.source_stack_signature
        project = Project(
            projectFile=str(self.root / "mixed.proj_startrails"),
            outputFiles=[legacy, keep],
        )
        restored = jsonpickle.decode(jsonpickle.encode(project))
        self.assertIs(preferred_stacked_output(restored.outputFiles), restored.outputFiles[1])
        self.assertIsNone(restored.outputFiles[0].source_stack_signature)

    def test_legacy_operation_is_not_reused_and_canonical_extension_stays_stable(self):
        legacy_path = self.root / "legacy-stacked-200.tif"
        self.assertTrue(cv2.imwrite(str(legacy_path), np.full((6, 6, 3), 20, np.uint8)))
        legacy = OutputFile(legacy_path.name, str(legacy_path), OP_STACKED_KEEP)
        legacy.sourceMap = "legacy.sources.json"
        legacy.sourceStack = "legacy-stack.tif"
        legacy.gapMask = "legacy-mask.tif"
        legacy.source_stack_signature = {"size": 3, "mtime_ns": 4}
        legacy_metadata = (
            legacy.basename, legacy.path, legacy.operation, legacy.sourceMap,
            legacy.sourceStack, legacy.gapMask, legacy.source_stack_signature,
        )
        project = Project(
            projectFile=str(self.root / "stable.proj_startrails"),
            outputFiles=[legacy],
        )
        app = self.make_app(project)
        tif_path = self.root / "frame.tif"
        self.assertTrue(cv2.imwrite(str(tif_path), np.full((6, 6, 3), 40, np.uint8)))
        app.project.rawInputFiles = [InputFile(tif_path.name, str(tif_path))]
        first = app.doStack(False, lambda *args: None, useGPU=False)
        self.assertIsNot(first, legacy)
        self.assertEqual(Path(first.path).suffix, ".tif")
        self.assertIn(legacy, app.getOutputFileList())

        # Reloading the project preserves the legacy record and the canonical role.
        app.project = jsonpickle.decode(jsonpickle.encode(app.project))
        app._workflow = None
        restored_legacy = next(record for record in app.project.outputFiles if record.path == legacy.path)
        self.assertEqual(
            (
                restored_legacy.basename, restored_legacy.path, restored_legacy.operation,
                restored_legacy.sourceMap, restored_legacy.sourceStack, restored_legacy.gapMask,
                restored_legacy.source_stack_signature,
            ),
            legacy_metadata,
        )

        jpg_path = self.root / "frame.jpg"
        self.assertTrue(cv2.imwrite(str(jpg_path), np.full((6, 6, 3), 80, np.uint8)))
        app.project.rawInputFiles = [InputFile(jpg_path.name, str(jpg_path))]
        second = app.doStack(False, lambda *args: None, useGPU=False)
        self.assertIs(second, next(
            record for record in app.project.outputFiles
            if record.path == first.path
        ))
        self.assertEqual(second.path, first.path)
        self.assertEqual(Path(second.path).suffix, ".tif")
        self.assertFalse((Path(first.path).parent / "startrails-stacked-keep.jpg").exists())
        self.assertEqual(
            (
                restored_legacy.basename, restored_legacy.path, restored_legacy.operation,
                restored_legacy.sourceMap, restored_legacy.sourceStack, restored_legacy.gapMask,
                restored_legacy.source_stack_signature,
            ),
            legacy_metadata,
        )

    def test_missing_canonical_stacked_output_is_ignored_and_fallback_uses_newest(self):
        missing_path = self.root / "startrails-stacked.tif"
        older_path = self.root / "legacy-older.tif"
        newer_path = self.root / "legacy-newer.tif"
        older_path.write_bytes(b"older")
        newer_path.write_bytes(b"newer")
        missing = OutputFile(missing_path.name, str(missing_path), OP_STACKED_REMOVE, mtime=400)
        older = OutputFile(older_path.name, str(older_path), OP_STACKED_REMOVE, mtime=100)
        newer = OutputFile(newer_path.name, str(newer_path), OP_STACKED_KEEP, mtime=200)
        self.assertFalse(missing_path.exists())
        self.assertIsNone(preferred_stacked_output([missing]))
        self.assertIs(preferred_stacked_output([missing, older, newer]), newer)

    def test_filled_output_ignores_missing_final_and_mask_records(self):
        missing_final_path = self.root / "startrails-final.tif"
        mask_path = self.root / "startrails-final-mask.tif"
        legacy_path = self.root / "legacy-final.tif"
        mask_path.write_bytes(b"mask")
        legacy_path.write_bytes(b"legacy")
        missing_final = OutputFile(missing_final_path.name, str(missing_final_path), OP_FILL_GAPS)
        mask = OutputFile(mask_path.name, str(mask_path), OP_FILL_GAPS_MASK)
        legacy = OutputFile(legacy_path.name, str(legacy_path), OP_FILL_GAPS)
        self.assertFalse(missing_final_path.exists())
        self.assertIsNone(filled_output([missing_final, mask]))
        self.assertIs(filled_output([missing_final, mask, legacy]), legacy)

    def test_startrails_project_defaults_and_migration_at_load_boundary(self):
        import json
        from startrails.lib.project_startrails import EMPTY_CORRECTIONS_SIGNATURE, Project
        from startrails.lib.startrails.defaults import (
            DEFAULT_PROJECT_FILENAME,
            STARTRAILS_DEFAULTS,
        )

        self.assertEqual(STARTRAILS_DEFAULTS.sort_by, "date")
        self.assertEqual(STARTRAILS_DEFAULTS.sort_order, "asc")
        self.assertEqual(STARTRAILS_DEFAULTS.fade_mode, 3)
        self.assertEqual(STARTRAILS_DEFAULTS.fade_amount, 10)
        self.assertEqual(STARTRAILS_DEFAULTS.batch_size, 1)
        self.assertTrue(STARTRAILS_DEFAULTS.use_gpu)
        self.assertIsNone(STARTRAILS_DEFAULTS.streaks_removed)
        self.assertEqual(STARTRAILS_DEFAULTS.conf_threshold, 0.3)
        self.assertEqual(STARTRAILS_DEFAULTS.merge_threshold, 0.2)
        self.assertEqual(STARTRAILS_DEFAULTS.merge_method, "COLLINEAR")

        proj = Project()
        self.assertEqual(proj.projectFile, DEFAULT_PROJECT_FILENAME)
        self.assertEqual(proj.sortBy, STARTRAILS_DEFAULTS.sort_by)
        self.assertEqual(proj.sortOrder, STARTRAILS_DEFAULTS.sort_order)
        self.assertEqual(proj.fadeMode, STARTRAILS_DEFAULTS.fade_mode)
        self.assertEqual(proj.fadeAmount, STARTRAILS_DEFAULTS.fade_amount)
        self.assertEqual(proj.batchSize, STARTRAILS_DEFAULTS.batch_size)
        self.assertEqual(proj.useGPU, STARTRAILS_DEFAULTS.use_gpu)
        self.assertEqual(proj.streaksRemoved, STARTRAILS_DEFAULTS.streaks_removed)
        self.assertEqual(proj.applied_corrections, 0)
        self.assertEqual(proj.applied_corrections_signature, EMPTY_CORRECTIONS_SIGNATURE)
        self.assertFalse(proj.corrections_pending())

        app = self.make_app()

        # py/state format: blank, missing, and None settings fall back to defaults.
        state_file = self.root / "legacy_state.proj_startrails"
        state_file.write_text(json.dumps({
            "py/object": "startrails.lib.project.Project",
            "py/state": {
                "rawInputFiles": [],
                "outputFiles": [],
                "operations": {},
                "projectFile": str(state_file),
                "sortBy": "",
                "sortOrder": None,
                "fadeMode": 0,
                "batchSize": 0,
                "useGPU": False,
                "streaksRemoved": False,
            },
        }))
        app.loadProject(str(state_file))
        project = app.project
        self.assertEqual(project.projectFile, str(state_file))
        self.assertEqual(project.sortBy, STARTRAILS_DEFAULTS.sort_by)
        self.assertEqual(project.sortOrder, STARTRAILS_DEFAULTS.sort_order)
        self.assertEqual(project.fadeMode, 0)
        self.assertEqual(project.fadeAmount, STARTRAILS_DEFAULTS.fade_amount)
        self.assertEqual(project.batchSize, 0)
        self.assertFalse(project.useGPU)
        self.assertFalse(project.streaksRemoved)
        self.assertEqual(project.streaks_model, "v4N")
        self.assertTrue(project.include_foreground)
        self.assertIsNone(project.sky_mask_path)
        self.assertEqual(project.applied_corrections, 0)
        self.assertEqual(project.applied_corrections_signature, EMPTY_CORRECTIONS_SIGNATURE)
        self.assertFalse(project.corrections_pending())

        # Flat jsonpickle format bypasses __setstate__; the app load boundary restores it.
        flat_file = self.root / "legacy_flat.proj_startrails"
        flat_file.write_text(json.dumps({
            "py/object": "startrails.lib.project.Project",
            "projectFile": str(flat_file),
            "rawInputFiles": [],
            "outputFiles": [],
            "operations": {},
            "applied_corrections": 2,
        }))
        app.loadProject(str(flat_file))
        project = app.project
        self.assertEqual(project.projectFile, str(flat_file))
        self.assertEqual(project.sortBy, STARTRAILS_DEFAULTS.sort_by)
        self.assertEqual(project.sortOrder, STARTRAILS_DEFAULTS.sort_order)
        self.assertEqual(project.fadeMode, STARTRAILS_DEFAULTS.fade_mode)
        self.assertEqual(project.fadeAmount, STARTRAILS_DEFAULTS.fade_amount)
        self.assertEqual(project.batchSize, STARTRAILS_DEFAULTS.batch_size)
        self.assertTrue(project.useGPU)
        self.assertIsNone(project.streaksRemoved)
        self.assertEqual(project.applied_corrections, 2)
        self.assertIsNone(project.applied_corrections_signature)
        self.assertTrue(project.corrections_pending())
        project.rawInputFiles.append(InputFile("frame.tif", str(self.root / "frame.tif")))
        project.rawInputFiles[0].streaksManualMasks.append(
            np.array([[0, 0], [2, 0], [2, 2]], dtype=np.int64)
        )
        self.assertTrue(project.corrections_pending())
        project.rawInputFiles[0].streaksManualMasks.clear()
        self.assertTrue(project.corrections_pending())

        # py/state round-trip: a positive legacy count without a signature is also unknown.
        roundtrip_file = self.root / "legacy_roundtrip.proj_startrails"
        roundtrip_project = Project(projectFile=str(roundtrip_file))
        roundtrip_project.applied_corrections = 2
        del roundtrip_project.applied_corrections_signature
        roundtrip_file.write_text(jsonpickle.encode(roundtrip_project, indent=2))
        app.loadProject(str(roundtrip_file))
        self.assertEqual(app.project.applied_corrections, 2)
        self.assertIsNone(app.project.applied_corrections_signature)
        self.assertTrue(app.project.corrections_pending())

    def test_correction_signature_tracks_applied_state_and_vertex_edits(self):
        from startrails.lib.project_startrails import EMPTY_CORRECTIONS_SIGNATURE

        app = self.make_app()
        paths = []
        for index in range(2):
            path = self.root / f"correction-frame-{index}.jpg"
            self.assertTrue(cv2.imwrite(str(path), np.full((6, 6, 3), 40 + index, np.uint8)))
            paths.append(path)
        included = InputFile(paths[0].name, str(paths[0]))
        excluded = InputFile(paths[1].name, str(paths[1]))
        excluded.excludeFromStack = True
        excluded.streaksManualMasks.append(np.array([[0, 0], [2, 0], [2, 2]], dtype=np.int64))
        app.project.rawInputFiles = [included, excluded]

        self.assertEqual(app.project.corrections_count(), 0)
        self.assertFalse(app.project.corrections_pending())

        excluded.excludeFromStack = False
        signature = app.project.corrections_signature()
        excluded.streaksManualMasks[0] = np.asarray(
            excluded.streaksManualMasks[0], dtype=np.int32
        ).reshape(-1, 1, 2)
        self.assertEqual(app.project.corrections_count(), 1)
        self.assertEqual(app.project.corrections_signature(), signature)
        self.assertTrue(app.project.corrections_pending())

        # Keep never publishes corrections.
        app.doStack(False, lambda *args: None, useGPU=False)
        self.assertEqual(app.project.applied_corrections, 0)
        self.assertEqual(app.project.applied_corrections_signature, EMPTY_CORRECTIONS_SIGNATURE)
        self.assertTrue(app.project.corrections_pending())

        # Remove applies the current corrections.
        app.doStack(True, lambda *args: None, useGPU=False)
        self.assertEqual(app.project.applied_corrections, 1)
        self.assertEqual(app.project.applied_corrections_signature, signature)
        self.assertFalse(app.project.corrections_pending())

        # Applied state survives a real project reload.
        reloaded = self.make_app()
        reloaded.loadProject(app.project.projectFile)
        self.assertEqual(reloaded.project.applied_corrections, 1)
        self.assertEqual(reloaded.project.applied_corrections_signature, signature)
        self.assertFalse(reloaded.project.corrections_pending())

        # Moving a vertex keeps the count but changes the applied signature.
        corrected = reloaded.project.rawInputFiles[1]
        corrected.streaksManualMasks[0][1] = [3, 0]
        self.assertEqual(reloaded.project.corrections_count(), 1)
        self.assertTrue(reloaded.project.corrections_pending())

        # Removing the correction is also pending despite no remaining polygons.
        corrected.streaksManualMasks.clear()
        self.assertEqual(reloaded.project.corrections_count(), 0)
        self.assertTrue(reloaded.project.corrections_pending())

        # Deleted polygons are user corrections too.
        corrected.streaksManualDeletedMasks.append(
            np.array([[1, 1], [3, 1], [3, 3]], dtype=np.int64)
        )
        self.assertEqual(reloaded.project.corrections_count(), 1)
        self.assertTrue(reloaded.project.corrections_pending())

    def test_failed_or_cancelled_stack_preserves_applied_corrections(self):
        from concurrent.futures import CancelledError
        from unittest.mock import patch

        app = self.make_app()
        path = self.root / "cancelled-frame.jpg"
        self.assertTrue(cv2.imwrite(str(path), np.full((6, 6, 3), 80, np.uint8)))
        input_file = InputFile(path.name, str(path))
        input_file.streaksManualMasks.append(np.array([[0, 0], [2, 0], [2, 2]], dtype=np.int64))
        app.project.rawInputFiles = [input_file]
        app.doStack(True, lambda *args: None, useGPU=False)
        applied_count = app.project.applied_corrections
        applied_signature = app.project.applied_corrections_signature
        self.assertEqual(applied_count, 1)

        input_file.streaksManualMasks[0][1] = [3, 0]
        self.assertTrue(app.project.corrections_pending())

        def cancel(total, increment, count, done, data):
            if increment:
                app.activeOperation.requestInterrupt()

        with self.assertRaises(CancelledError):
            app.doStack(True, cancel, useGPU=False)
        self.assertEqual(app.project.applied_corrections, applied_count)
        self.assertEqual(app.project.applied_corrections_signature, applied_signature)
        self.assertTrue(app.project.corrections_pending())

        with patch("startrails.op.startrails.stack_images.imwrite", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                app.doStack(True, lambda *args: None, useGPU=False)
        self.assertEqual(app.project.applied_corrections, applied_count)
        self.assertEqual(app.project.applied_corrections_signature, applied_signature)
        self.assertTrue(app.project.corrections_pending())
