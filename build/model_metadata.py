"""Audit release models for private paths and sanitize PyTorch checkpoint metadata without loading it."""

import argparse
from collections.abc import Iterable
from pathlib import Path, PureWindowsPath
import pickle
import pickletools
import re
import shutil
import struct
from tempfile import NamedTemporaryFile
from zipfile import ZipFile, is_zipfile

PRIVATE_HOME_PATH = re.compile(rb"(?:/(?:home|Users|root)/|[A-Za-z]:[\\/]Users[\\/])")
SCAN_CHUNK_BYTES = 1024 * 1024
SCAN_OVERLAP_BYTES = 64
UNICODE_OPCODES = frozenset({"UNICODE", "BINUNICODE", "SHORT_BINUNICODE", "BINUNICODE8"})


def _contains_private_path(stream) -> bool:
    tail = b""
    while chunk := stream.read(SCAN_CHUNK_BYTES):
        data = tail + chunk
        if PRIVATE_HOME_PATH.search(data):
            return True
        tail = data[-SCAN_OVERLAP_BYTES:]
    return False


def audit_model_metadata(paths: Iterable[Path]) -> None:
    """Reject private home paths, including inside compressed model archives, without unpickling models."""
    findings = []
    for path in paths:
        if is_zipfile(path):
            with ZipFile(path) as archive:
                for entry in archive.infolist():
                    with archive.open(entry) as stream:
                        if _contains_private_path(stream):
                            findings.append(f"{path.name}: {entry.filename}")
        else:
            with path.open("rb") as stream:
                if _contains_private_path(stream):
                    findings.append(f"{path.parent.name}/{path.name}")
    if findings:
        # Report artifact locations, never echo the private strings into build logs.
        raise ValueError("Private home-directory paths found in model metadata: " + "; ".join(findings))


def _sanitize_pickle_metadata(data: bytes) -> bytes:
    operations = list(pickletools.genops(data))
    replacements = {}
    for index, (opcode, value, position) in enumerate(operations):
        if opcode.name not in UNICODE_OPCODES or not PRIVATE_HOME_PATH.search(value.encode("utf-8")):
            continue
        if not PRIVATE_HOME_PATH.match(value.encode("utf-8")):
            raise ValueError("Private home path embedded in checkpoint text; clean that text before exporting.")
        encoded = PureWindowsPath(value).name.encode("utf-8")
        replacements[index] = pickle.BINUNICODE + struct.pack("<I", len(encoded)) + encoded
    if not replacements:
        return data
    pieces = []
    for index, (opcode, _, position) in enumerate(operations):
        # Frames are optional. Remove their old byte counts when string lengths change;
        # all memo indices and non-string pickle instructions remain intact.
        if opcode.name == "FRAME":
            continue
        end = operations[index + 1][2] if index + 1 < len(operations) else len(data)
        pieces.append(replacements[index] if index in replacements else data[position:end])
    return b"".join(pieces)


def sanitize_checkpoint_metadata(path: Path) -> bool:
    """Normalize absolute home paths to basenames in a checkpoint's pickle strings; preserve tensor entries exactly."""
    with ZipFile(path) as archive:
        replacements = {}
        for entry in archive.infolist():
            if entry.filename.endswith("/data.pkl"):
                original = archive.read(entry)
                sanitized = _sanitize_pickle_metadata(original)
                if sanitized != original:
                    replacements[entry.filename] = sanitized
        if not replacements:
            return False
        temporary = None
        try:
            with NamedTemporaryFile(dir=path.parent, prefix=".model-metadata-", suffix=path.suffix, delete=False) as stream:
                temporary = Path(stream.name)
            with ZipFile(temporary, "w") as output:
                output.comment = archive.comment
                for entry in archive.infolist():
                    if entry.filename in replacements:
                        output.writestr(entry, replacements[entry.filename])
                    else:
                        with archive.open(entry) as source, output.open(entry, "w") as target:
                            shutil.copyfileobj(source, target)
            temporary.chmod(path.stat().st_mode & 0o777)
            audit_model_metadata([temporary])
            # Close the input before replacing it, including on Windows.
        except BaseException:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    paths = [path for path in sorted(args.directory.rglob("*")) if path.is_file()
             and "__pycache__" not in path.parts and path.suffix not in {".pyc", ".pyo"}
             and not path.name.startswith(".")]
    audit_model_metadata(paths)
    print(f"Audited {len(paths)} model files: no private home-directory paths found.")


if __name__ == "__main__":
    main()
