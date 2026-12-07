"""Release metadata must not disclose machine paths or modify tensor payloads during cleanup."""

from pathlib import Path
import pickle
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZIP_DEFLATED, ZipFile

from build.model_metadata import audit_model_metadata, sanitize_checkpoint_metadata


class ModelMetadataTests(unittest.TestCase):
    def test_checkpoint_cleanup_preserves_tensors_and_supports_framed_pickles(self):
        private_paths = (
            "/" + "home/alice/training/data.yaml",
            "/" + "Users/alice/checkpoints/initial.pt",
            "C:" + "\\Users\\Alice Example\\runs\\train",
        )
        for protocol in (2, 5):
            with self.subTest(protocol=protocol), TemporaryDirectory() as directory:
                path = Path(directory) / "detector.pt"
                data = {"paths": private_paths, "names": {0: "streak"}, "enabled": False, "value": None}
                tensors = bytes(range(256)) * 4
                with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
                    archive.writestr("model/data.pkl", pickle.dumps(data, protocol=protocol))
                    archive.writestr("model/data/0", tensors)
                    archive.writestr("model/version", b"3\n")
                with self.assertRaisesRegex(ValueError, "Private home-directory paths") as error:
                    audit_model_metadata([path])
                self.assertNotIn(private_paths[0], str(error.exception))
                self.assertTrue(sanitize_checkpoint_metadata(path))
                with ZipFile(path) as archive:
                    cleaned = pickle.loads(archive.read("model/data.pkl"))
                    self.assertEqual(cleaned, {**data, "paths": ("data.yaml", "initial.pt", "train")})
                    self.assertEqual(archive.read("model/data/0"), tensors)
                    self.assertEqual(archive.read("model/version"), b"3\n")
                audit_model_metadata([path])
                saved = path.read_bytes()
                self.assertFalse(sanitize_checkpoint_metadata(path))
                self.assertEqual(path.read_bytes(), saved)

    def test_audit_finds_paths_in_plain_metadata_and_compressed_graphs(self):
        private_path = "/" + "home/alice/private/data.yaml"
        with TemporaryDirectory() as directory:
            metadata = Path(directory) / "metadata.yaml"
            metadata.write_text(f"description: trained on {private_path}\n")
            with self.assertRaisesRegex(ValueError, "metadata.yaml"):
                audit_model_metadata([metadata])
            graph = Path(directory) / "model.pt"
            with ZipFile(graph, "w", compression=ZIP_DEFLATED) as archive:
                archive.writestr("model/code/source.txt", private_path)
            with self.assertRaisesRegex(ValueError, "model/code/source.txt"):
                audit_model_metadata([graph])
