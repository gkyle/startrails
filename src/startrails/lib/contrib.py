"""Client for the StarTrails training data contribution service.

Implements the training contribution service's ingestion API.
Handles flat packaging, proof-of-work (PoW) challenge solving, deterministic
multipart encoding, and receipt handling.
"""

from collections.abc import Callable
from copy import copy
import hashlib
import io
import json
import os
import random
import re
import urllib.error
import urllib.request
import uuid
import zipfile

DEFAULT_CONTRIB_API_BASE_URL: str = "https://contrib.kylescholz.com"
DEFAULT_CONTRIB_PROJECT: str = "startrails"
DEFAULT_CONTRIB_TRAINING_SET: str = "streaks"

MAX_UPLOAD_REQUEST_BYTES: int = 100 * 1024 * 1024  # 100 MiB
MAX_DECLARED_UNCOMPRESSED_BYTES: int = 250 * 1024 * 1024  # 250 MiB
MAX_ZIP_ENTRIES_COUNT: int = 3000
MAX_ENTRY_NAME_BYTES: int = 255
MAX_POW_DIFFICULTY_BITS: int = 32
DEFAULT_HTTP_TIMEOUT_SECONDS: int = 60
ZIP_LOCAL_HEADER_BYTES = 30
ZIP_CENTRAL_HEADER_BYTES = 46
ZIP_END_RECORD_BYTES = 22

EMAIL_PATTERN = re.compile(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$")


class ContributionError(Exception):
    """Base exception for contribution pipeline errors."""


class PoWError(ContributionError):
    """Proof-of-work challenge retrieval or solving failure."""


class ArchiveError(ContributionError):
    """Generated contribution archive violates volume, count, or format rules."""


class UploadApiError(ContributionError):
    """Contribution service returned a non-success response."""

    def __init__(
        self,
        status_code: int,
        error_code: str,
        detail: str,
        retry_after: int | None = None,
    ):
        self.status_code = status_code
        self.error_code = error_code
        self.detail = detail
        self.retry_after = retry_after
        message = f"HTTP {status_code} ({error_code}): {detail}"
        if retry_after is not None:
            message += f" (retry after {retry_after}s)"
        super().__init__(message)


def _training_groups(names: list[str]) -> list[list[str]]:
    """Keep streak labels with their crops and the sky image with its mask."""
    groups: dict[tuple[str, str], list[str]] = {}
    sky_pair = {"image.jpg", "mask.png"}
    has_sky_pair = sky_pair.issubset(names)
    for name in names:
        key = ("sky", "") if has_sky_pair and name in sky_pair else ("stem", os.path.splitext(name)[0])
        groups.setdefault(key, []).append(name)
    return list(groups.values())


def package_training_directory(source_dir: str) -> tuple[bytes, int]:
    """Package flat training crops and label files into an in-memory ZIP archive.

    Returns:
        (zip_bytes, file_count)

    Raises:
        ArchiveError: If the directory is empty, invalid, or no example fits the archive limits.
    """
    if not os.path.isdir(source_dir):
        raise ArchiveError(f"Training directory does not exist: {source_dir}")

    entry_names = sorted(os.listdir(source_dir))
    if not entry_names:
        raise ArchiveError("No training crops were generated from streak corrections.")

    sizes = {}
    for name in entry_names:
        file_path = os.path.join(source_dir, name)
        if os.path.isdir(file_path):
            raise ArchiveError(f"Directory entry '{name}' found; training archives must be flat.")
        if not os.path.isfile(file_path):
            continue
        if "/" in name or "\\" in name or ".." in name:
            raise ArchiveError(f"Invalid entry name '{name}'; paths are not permitted.")
        if len(name.encode("utf-8")) > MAX_ENTRY_NAME_BYTES:
            raise ArchiveError(f"Entry name '{name}' exceeds {MAX_ENTRY_NAME_BYTES} bytes.")
        sizes[name] = os.path.getsize(file_path)

    if not sizes:
        raise ArchiveError("No files found in training export directory.")

    groups = _training_groups(list(sizes))
    if len(sizes) > MAX_ZIP_ENTRIES_COUNT or sum(sizes.values()) > MAX_DECLARED_UNCOMPRESSED_BYTES:
        random.shuffle(groups)
    selected = []
    total_size = 0
    for group in groups:
        group_size = sum(sizes[name] for name in group)
        if (len(selected) + len(group) <= MAX_ZIP_ENTRIES_COUNT
                and total_size + group_size <= MAX_DECLARED_UNCOMPRESSED_BYTES):
            selected.extend(group)
            total_size += group_size

    if not selected:
        raise ArchiveError("No complete training example fits the archive limits.")

    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name in selected:
            zf.write(os.path.join(source_dir, name), arcname=name)
    return zip_buffer.getvalue(), len(selected)


def solve_pow(
    challenge: str,
    difficulty_bits: int,
    max_iterations: int = 10_000_000,
    is_cancelled: Callable[[], bool] | None = None,
) -> int:
    """Solve an advertised proof-of-work challenge off the UI thread.

    Finds the smallest integer `solution >= 0` such that SHA-256(challenge + ":" + solution)
    has at least `difficulty_bits` leading zero bits.
    """
    if not (1 <= difficulty_bits <= MAX_POW_DIFFICULTY_BITS):
        raise PoWError(f"Invalid PoW difficulty {difficulty_bits}; must be 1-{MAX_POW_DIFFICULTY_BITS} bits.")

    prefix = f"{challenge}:".encode("ascii")
    nonce = 0
    while nonce < max_iterations:
        if is_cancelled is not None and is_cancelled():
            raise ContributionError("PoW solving cancelled by user.")

        digest = hashlib.sha256(prefix + str(nonce).encode("ascii")).digest()
        if int.from_bytes(digest, "big") >> (256 - difficulty_bits) == 0:
            return nonce
        nonce += 1

    raise PoWError(f"Exceeded {max_iterations} attempts solving challenge.")


def build_multipart_payload(
    fields: dict[str, str | None],
    file_bytes: bytes,
    file_part_name: str = "file",
    filename: str = "bundle.zip",
    boundary: str | None = None,
) -> tuple[bytes, str]:
    """Build a deterministic multipart/form-data body and Content-Type header."""
    if boundary is None:
        boundary = "----StarTrailsBoundary" + uuid.uuid4().hex

    body = io.BytesIO()
    for name, value in fields.items():
        if value is None or value == "":
            continue
        body.write(f"--{boundary}\r\n".encode("ascii"))
        body.write(
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("ascii")
        )
        body.write(str(value).encode("utf-8") + b"\r\n")

    body.write(f"--{boundary}\r\n".encode("ascii"))
    body.write(
        f'Content-Disposition: form-data; name="{file_part_name}"; filename="{filename}"\r\n'.encode("ascii")
    )
    body.write(b"Content-Type: application/zip\r\n\r\n")
    body.write(file_bytes + b"\r\n")
    body.write(f"--{boundary}--\r\n".encode("ascii"))

    raw = body.getvalue()
    content_type = f"multipart/form-data; boundary={boundary}"
    return raw, content_type


def _trim_archive(zip_bytes: bytes, max_bytes: int) -> bytes:
    """Randomly select complete training examples that fit in a ZIP byte budget."""
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as source:
        infos = {info.filename: info for info in source.infolist()}
        groups = _training_groups(list(infos))
        random.shuffle(groups)
        # ZIP local and central headers plus the end-of-central-directory record.
        used = ZIP_END_RECORD_BYTES + len(source.comment)
        selected = []
        for group in groups:
            size = sum(
                ZIP_LOCAL_HEADER_BYTES + ZIP_CENTRAL_HEADER_BYTES
                + 2 * len(name.encode("utf-8")) + 2 * len(infos[name].extra)
                + len(infos[name].comment) + infos[name].compress_size
                for name in group
            )
            if used + size <= max_bytes:
                selected.append(group)
                used += size

        while selected:
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as target:
                target.comment = source.comment
                for group in selected:
                    for name in group:
                        info = infos[name]
                        target.writestr(copy(info), source.read(info))
            result = buffer.getvalue()
            if len(result) <= max_bytes:
                return result
            selected.pop()
    raise ArchiveError("No complete training example fits within the upload request limit.")


class ContributionClient:
    """Client for negotiating PoW and submitting training data bundles."""

    def __init__(
        self,
        base_url: str | None = None,
        timeout_seconds: int = DEFAULT_HTTP_TIMEOUT_SECONDS,
    ):
        if base_url is not None:
            self.base_url = base_url.rstrip("/")
        else:
            self.base_url = os.environ.get("CONTRIB_API_BASE_URL", DEFAULT_CONTRIB_API_BASE_URL).rstrip("/")
        self.timeout_seconds = timeout_seconds

    def get_challenge(self) -> dict:
        """Request a fresh proof-of-work challenge token."""
        url = f"{self.base_url}/api/v1/challenge"
        req = urllib.request.Request(url, headers={"Cache-Control": "no-store"}, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            retry_after = err.headers.get("Retry-After")
            retry_val = int(retry_after) if retry_after and retry_after.isdigit() else None
            try:
                body = json.loads(err.read().decode("utf-8"))
                error_code = body.get("error", "http_error")
                detail = body.get("detail", str(err))
            except Exception:
                error_code = "http_error"
                detail = str(err)
            raise UploadApiError(err.code, error_code, detail, retry_val) from err
        except OSError as err:
            raise ContributionError(f"Could not reach contribution server: {err}") from err

        if data.get("algorithm") != "sha256":
            raise PoWError(f"Unsupported PoW algorithm: {data.get('algorithm')}")

        return data

    def upload_contribution(
        self,
        body_bytes: bytes,
        content_type: str,
        challenge: str,
        solution: int,
        idempotency_key: str | None = None,
    ) -> dict:
        """POST an admitted multipart body with PoW headers to /api/v1/contributions."""
        if len(body_bytes) > MAX_UPLOAD_REQUEST_BYTES:
            raise ArchiveError(
                f"Total request payload ({len(body_bytes)} bytes) exceeds limit of {MAX_UPLOAD_REQUEST_BYTES} bytes."
            )

        if idempotency_key is None:
            idempotency_key = str(uuid.uuid4())

        digest = hashlib.sha256(body_bytes).hexdigest()
        headers = {
            "Content-Type": content_type,
            "Content-Length": str(len(body_bytes)),
            "Idempotency-Key": idempotency_key,
            "X-Content-SHA256": digest,
            "X-PoW-Challenge": challenge,
            "X-PoW-Solution": str(solution),
            "Cache-Control": "no-store",
        }

        url = f"{self.base_url}/api/v1/contributions"
        req = urllib.request.Request(url, data=body_bytes, headers=headers, method="POST")

        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                receipt = json.loads(resp.read().decode("utf-8"))
                return receipt
        except urllib.error.HTTPError as err:
            retry_after = err.headers.get("Retry-After")
            retry_val = int(retry_after) if retry_after and retry_after.isdigit() else None
            try:
                body = json.loads(err.read().decode("utf-8"))
                error_code = body.get("error", "http_error")
                detail = body.get("detail", str(err))
            except Exception:
                error_code = "http_error"
                detail = str(err)
            raise UploadApiError(err.code, error_code, detail, retry_val) from err
        except OSError as err:
            raise ContributionError(f"Contribution upload failed: {err}") from err

    def submit_bundle(
        self,
        zip_bytes: bytes,
        project: str = DEFAULT_CONTRIB_PROJECT,
        training_set: str = DEFAULT_CONTRIB_TRAINING_SET,
        app_version: str | None = None,
        model_version: str | None = None,
        user_email: str | None = None,
        user_comments: str | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict:
        """End-to-end package, challenge solve, and upload."""
        if user_email:
            user_email = user_email.strip()
            if not EMAIL_PATTERN.fullmatch(user_email):
                raise ContributionError("Invalid contact email format.")

        fields = {
            "project": project,
            "training_set": training_set,
            "app_version": app_version,
            "model_version": model_version,
            "user_email": user_email if user_email else None,
            "user_comments": user_comments.strip() if user_comments else None,
        }

        if is_cancelled is not None and is_cancelled():
            raise ContributionError("Operation cancelled.")

        boundary = "----StarTrailsBoundary" + uuid.uuid4().hex
        overhead, _ = build_multipart_payload(fields, b"", boundary=boundary)
        if len(overhead) + len(zip_bytes) > MAX_UPLOAD_REQUEST_BYTES:
            zip_bytes = _trim_archive(zip_bytes, MAX_UPLOAD_REQUEST_BYTES - len(overhead))
        body_bytes, content_type = build_multipart_payload(fields, zip_bytes, boundary=boundary)

        if is_cancelled is not None and is_cancelled():
            raise ContributionError("Operation cancelled.")

        challenge_data = self.get_challenge()
        token = challenge_data["challenge"]
        bits = int(challenge_data["difficulty_bits"])

        if is_cancelled is not None and is_cancelled():
            raise ContributionError("Operation cancelled.")

        solution = solve_pow(token, bits, is_cancelled=is_cancelled)

        if is_cancelled is not None and is_cancelled():
            raise ContributionError("Operation cancelled.")

        return self.upload_contribution(body_bytes, content_type, token, solution)
