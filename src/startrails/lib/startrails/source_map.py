"""Persistent, per-channel provenance for a particular completed stack."""
from contextlib import nullcontext
from collections import OrderedDict
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
from threading import Lock

import cv2
import numpy as np

from startrails.lib.artifacts import ArtifactTransaction
from startrails.lib.file import OP_FILL_GAPS, output_sidecar_path
from startrails.lib.signatures import read_file_identity


class SourceMapError(ValueError):
    """An unavailable map or source, with an explanation suitable for the UI."""


@dataclass
class SourceLookup:
    candidates: list = field(default_factory=list)
    message: str = ""


def source_dtype(count):
    # Reserve the largest value for black/masked pixels with no contribution.
    return np.uint16 if count <= np.iinfo(np.uint16).max else np.uint32


def signature(path):
    identity = read_file_identity(path)
    return {"size": identity.size, "mtime_ns": identity.mtime_ns}


class _LookupImageCache:
    """Bound decoded lookup images by bytes, without retaining open files."""

    def __init__(self, max_bytes=256 * 1024**2):
        self.max_bytes = max_bytes
        self._images = OrderedDict()
        self._bytes = 0
        self._lock = Lock()

    def read(self, path, stamp):
        key = os.path.normcase(os.path.abspath(path))
        with self._lock:
            cached = self._images.pop(key, None)
            if cached is not None:
                old_stamp, image = cached
                if old_stamp == stamp:
                    self._images[key] = cached
                    return image
                self._bytes -= image.nbytes
            image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
            if image is not None and image.nbytes <= self.max_bytes:
                while self._images and self._bytes + image.nbytes > self.max_bytes:
                    _, (_, evicted) = self._images.popitem(last=False)
                    self._bytes -= evicted.nbytes
                image.setflags(write=False)
                self._images[key] = (stamp, image)
                self._bytes += image.nbytes
            return image


_lookup_images = _LookupImageCache()


def relative_path(path, directory):
    try:
        return os.path.relpath(Path(path).resolve(), Path(directory).resolve())
    except ValueError:  # Different Windows drives.
        return str(Path(path).resolve())


def output_sidecar(output, name):
    return output_sidecar_path(output, name)


def _check_fill_basis(output):
    """Reject a fill whose producing stack cannot be verified as unchanged."""
    expected = getattr(output, "source_stack_signature", None)
    if expected is None:
        raise SourceMapError(
            "This gap-filled image has no verified source stack. Fill gaps again."
        )
    basis_path = output_sidecar(output, "sourceStack")
    if basis_path is None:
        raise SourceMapError("This gap-filled image does not record its source stack. Fill gaps again.")
    try:
        current = signature(basis_path)
    except OSError as error:
        raise SourceMapError("The stack used to fill gaps is unavailable. Fill gaps again.") from error
    if current != expected:
        raise SourceMapError(
            "The stack has changed since this gap-filled image was made. Fill gaps again."
        )


def save_source_map(output, owners, sources, settings, transaction=None, stack_path=None):
    """Write the array first, then its manifest.

    Published files keep canonical names. Sidecars are staged through the
    supplied ``ArtifactTransaction`` when the caller owns commit; otherwise a
    local transaction is committed here and ``output.sourceMap`` is attached
    only after that commit. The signature is read from the staged stack image
    whose size/mtime survive ``os.replace``.
    """
    image_path = Path(output.path).resolve()
    signature_path = Path(stack_path).resolve() if stack_path is not None else image_path
    array_path = image_path.with_name(image_path.name + ".sources.npy")
    manifest_path = image_path.with_name(image_path.name + ".sources.json")
    manifest = {
        "version": 1,
        "array": array_path.name,
        "shape": list(owners.shape),
        "dtype": owners.dtype.name,
        "no_source": int(np.iinfo(owners.dtype).max),
        "stack": image_path.name,
        "stack_signature": signature(signature_path),
        "settings": settings,
        "sources": sources,
    }
    supplied_transaction = transaction is not None
    transaction = transaction if supplied_transaction else ArtifactTransaction()
    with nullcontext(transaction) if supplied_transaction else transaction:
        staged_array = transaction.stage(array_path)
        with staged_array.open("wb") as stream:
            np.save(stream, owners, allow_pickle=False)
        staged_manifest = transaction.stage(manifest_path)
        with staged_manifest.open("w", encoding="utf-8") as stream:
            json.dump(manifest, stream, indent=2)
        if not supplied_transaction:
            transaction.commit()
    if not supplied_transaction:
        output.sourceMap = manifest_path.name
    return manifest_path.name


def snapshot_sources(files, output):
    directory = Path(output.path).resolve().parent
    return [{"id": file.sourceId, "path": relative_path(file.path, directory),
             "basename": file.basename, "signature": signature(file.path)} for file in files]


def load_source_map(output, *, mmap_mode=None):
    """Load and verify a map against its published stack before lookup or editing."""
    manifest_path = output_sidecar(output, "sourceMap")
    if manifest_path is None:
        raise SourceMapError("This output has no source map. Build a new stack.")
    owners = None
    try:
        with manifest_path.open(encoding="utf-8") as stream:
            manifest = json.load(stream)
        if manifest["version"] != 1:
            raise SourceMapError("This source map uses an unsupported version. Build a new stack.")
        if signature(manifest_path.parent / manifest["stack"]) != manifest["stack_signature"]:
            raise SourceMapError("The stacked image has changed since its source map was saved. Build a new stack.")
        owners = np.load(manifest_path.parent / manifest["array"], mmap_mode=mmap_mode, allow_pickle=False)
        if (list(owners.shape) != manifest["shape"] or owners.dtype.name != manifest["dtype"]
                or owners.dtype not in (np.dtype('uint16'), np.dtype('uint32'))
                or owners.ndim not in (2, 3)):
            raise SourceMapError("The source map does not match this stack. Build a new stack.")
        return manifest, owners
    except (OSError, ValueError, KeyError, TypeError, EOFError) as error:
        if owners is not None and getattr(owners, "_mmap", None) is not None:
            owners._mmap.close()
        if isinstance(error, SourceMapError):
            raise
        raise SourceMapError("The source map could not be read. Restore its sidecars or build a new stack.") from error


def locate_sources(output, files, x, y, radius=6, limit=8):
    """Read a small map region, reusing unchanged stack and gap-mask images."""
    manifest_path = output_sidecar(output, "sourceMap")
    if manifest_path is None:
        raise SourceMapError("This output has no source map. Build a new stack to use Locate Source.")
    if output.operation == OP_FILL_GAPS:
        _check_fill_basis(output)
    owners = None
    try:
        manifest, owners = load_source_map(output, mmap_mode="r")
        stack_path = manifest_path.parent / manifest["stack"]
        stack_stamp = manifest["stack_signature"]
        height, width = owners.shape[:2]
        if not (0 <= x < width and 0 <= y < height):
            return SourceLookup(message="Click inside the stacked image.")
        x, y = int(x), int(y)
        y0, y1 = max(0, y - radius), min(height, y + radius + 1)
        x0, x1 = max(0, x - radius), min(width, x + radius + 1)
        region = np.array(owners[y0:y1, x0:x1], copy=True)
        stack = _lookup_images.read(stack_path, stack_stamp)
        if stack is None or stack.shape != owners.shape:
            raise SourceMapError("The original stacked image could not be read. Restore it or build a new stack.")
        values = stack[y0:y1, x0:x1].astype(np.float32)
        del stack
        if region.ndim == 2:
            region, values = region[..., None], values[..., None]
        valid = region != manifest["no_source"]
        synthesized = False
        if output.operation == OP_FILL_GAPS:
            mask_path = output_sidecar(output, "gapMask")
            mask = (_lookup_images.read(mask_path, signature(mask_path))
                    if mask_path and mask_path.is_file() else None)
            if mask is None or mask.shape[:2] != (height, width):
                raise SourceMapError("The gap-fill mask is unavailable. Use Locate Source on the original stack.")
            synthesized = bool(np.any(mask[y, x]))
            patch = mask[y0:y1, x0:x1]
            if patch.ndim == 3:
                patch = np.any(patch != 0, axis=2)
            valid &= (patch == 0)[..., None]
        if np.any(valid & (region >= len(manifest["sources"]))):
            raise SourceMapError("The source map contains invalid source IDs. Build a new stack.")
        # Exact clicked contributors come first; nearby contrast helps thin streaks
        # compete with large areas of uninteresting background.
        yy, xx = np.mgrid[y0:y1, x0:x1]
        spatial = 1.0 / (1.0 + (xx - x)**2 + (yy - y)**2)
        contrast = np.maximum(values - np.median(values, axis=(0, 1)), 0)
        weights = (contrast + values * 0.01 + 1) * spatial[..., None]
        cy, cx = y - y0, x - x0
        exact_ids = set(region[cy, cx][valid[cy, cx]].tolist())
        ids, inverse = np.unique(region[valid], return_inverse=True)
        scores = np.bincount(inverse, weights=weights[valid])
        ranked = sorted(zip(ids.tolist(), scores.tolist()),
                        key=lambda pair: (pair[0] not in exact_ids, -pair[1], pair[0]))
        by_id = {file.sourceId: file for file in files}
        by_path = None
        candidates = []
        unavailable = 0
        for source_id, _ in ranked:
            source = manifest["sources"][source_id]
            file = by_id.get(source["id"])
            if file is None:
                # Resolving every path can mean thousands of filesystem/network
                # calls. Only old/reimported sources need this fallback.
                if by_path is None:
                    by_path = {os.path.normcase(str(Path(file.path).resolve())): file for file in files}
                source_path = (manifest_path.parent / source["path"]).resolve()
                file = by_path.get(os.path.normcase(str(source_path)))
            try:
                available = file is not None and signature(file.path) == source["signature"]
            except OSError:
                available = False
            if not available:
                unavailable += 1
                continue
            if file not in candidates:
                candidates.append(file)
            if len(candidates) >= limit:
                break
        message = ""
        if synthesized:
            message = "This pixel was generated by gap filling. Showing nearby original contributors."
        if unavailable:
            message += " Some source images are missing, changed, or no longer in this project."
        if not candidates:
            message += " No available source contributed in this area."
        return SourceLookup(candidates, message.strip())
    except SourceMapError:
        raise
    except (OSError, ValueError, KeyError, TypeError, IndexError, EOFError) as error:
        raise SourceMapError("The source map could not be read. Restore its sidecar files or build a new stack.") from error
    finally:
        if owners is not None and getattr(owners, "_mmap", None) is not None:
            owners._mmap.close()
