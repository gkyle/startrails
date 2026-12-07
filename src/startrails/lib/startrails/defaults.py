"""Shared defaults and configuration owner for StarTrails mode.

Keep this module dependency-free so low-level algorithms, workflow dispatch,
and project persistence share the same authoritative settings contracts.
"""

from dataclasses import dataclass
from typing import Final, Optional, Tuple

# Project identity and extension constants
PROJECT_TYPE_STARTRAILS: Final[str] = "startrails"
STARTRAILS_EXT: Final[str] = ".proj_startrails"
LEGACY_STARTRAILS_EXT: Final[str] = ".project.json"
DEFAULT_PROJECT_FILENAME: Final[str] = f"projects/default{STARTRAILS_EXT}"

# Stacking fade modes (mapped to UI segmented button: Off, Start, End, Both)
FADE_MODE_OFF: Final[int] = 0
FADE_MODE_START: Final[int] = 1
FADE_MODE_END: Final[int] = 2
FADE_MODE_BOTH: Final[int] = 3

# Stacking streaks handling (mapped to UI segmented button: Keep, Remove)
STREAKS_KEEP_INDEX: Final[int] = 0
STREAKS_REMOVE_INDEX: Final[int] = 1

# Streak detection merge methods
MERGE_METHOD_NMS: Final[str] = "NMS"
MERGE_METHOD_GREEDY_NMM: Final[str] = "GREEDYNMM"
MERGE_METHOD_COLLINEAR: Final[str] = "COLLINEAR"
MERGE_METHODS: Final[Tuple[str, ...]] = (
    MERGE_METHOD_NMS,
    MERGE_METHOD_GREEDY_NMM,
    MERGE_METHOD_COLLINEAR,
)

# Authoritative default values
DEFAULT_SORT_BY: Final[str] = "date"
DEFAULT_SORT_ORDER: Final[str] = "asc"
DEFAULT_FADE_MODE: Final[int] = FADE_MODE_BOTH
DEFAULT_FADE_AMOUNT_PERCENT: Final[int] = 10
DEFAULT_BATCH_SIZE: Final[int] = 1
DEFAULT_USE_GPU: Final[bool] = True
MIDDLE_FOREGROUND_REFERENCE: Final[str] = "middle"

DEFAULT_CONFIDENCE_THRESHOLD: Final[float] = 0.3
DEFAULT_MERGE_THRESHOLD: Final[float] = 0.2
DEFAULT_MERGE_METHOD: Final[str] = MERGE_METHOD_COLLINEAR
DEFAULT_MERGE_METHOD_INDEX: Final[int] = 2

PERCENT_SCALE: Final[float] = 100.0
STREAKS_TILE_SIZE: Final[int] = 512


@dataclass(frozen=True)
class StreaksModel:
    """Bundled detector identity and paths relative to the models directory."""

    label: str
    weights_path: str
    openvino_path: str


STREAKS_MODELS: Final[dict[str, StreaksModel]] = {
    "v4N": StreaksModel(
        "Detect Streaks v4N", "detectStreaks/streaks_v4n.pt", "detectStreaks/streaks_v4n_openvino_model",
    ),
    "v4L": StreaksModel(
        "Detect Streaks v4L", "detectStreaks/streaks_v4l.pt", "detectStreaks/streaks_v4l_openvino_model",
    ),
    "v3": StreaksModel(
        "Detect Streaks v3N", "detectStreaks/streaks.pt", "detectStreaks/streaks_openvino_model",
    ),
}


@dataclass(frozen=True)
class StartrailsSettings:
    """Authoritative defaults for persisted and runtime StarTrails settings."""

    # Stacking and project settings
    sort_by: str = DEFAULT_SORT_BY
    sort_order: str = DEFAULT_SORT_ORDER
    fade_mode: int = DEFAULT_FADE_MODE
    fade_amount: int = DEFAULT_FADE_AMOUNT_PERCENT
    batch_size: int = DEFAULT_BATCH_SIZE
    use_gpu: bool = DEFAULT_USE_GPU
    streaks_removed: Optional[bool] = None

    # Sky masking is optional for fixed-camera star trail sequences.
    include_foreground: bool = True
    foreground_reference_id: Optional[str] = MIDDLE_FOREGROUND_REFERENCE
    auto_mask_model: str = "nightstack"
    auto_mask_path: Optional[str] = None
    mask_search_radius: Optional[int] = None
    mask_erosion_pixels: int = 0
    mask_foliage_protection: bool = True

    # Streak detection defaults
    streaks_model: str = "v4N"
    conf_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD
    merge_threshold: float = DEFAULT_MERGE_THRESHOLD
    merge_method: str = DEFAULT_MERGE_METHOD


STARTRAILS_DEFAULTS: Final[StartrailsSettings] = StartrailsSettings()
