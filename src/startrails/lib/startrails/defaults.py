"""Shared defaults and configuration owner for StarTrails mode.

Keep this module dependency-free so low-level algorithms, workflow dispatch,
and project persistence share the same authoritative settings contracts.
"""

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Final, Optional, Tuple

from startrails.paths import APPLICATION_DIR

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


STREAKS_CONFIG_PATH: Final[Path] = APPLICATION_DIR / "models" / "detectStreaks" / "config.json"


def _resolve_model_relative_path(filename: str) -> str:
    path = Path(filename)
    if path.parts and path.parts[0] == "detectStreaks":
        return str(path)
    return str(Path("detectStreaks") / path)


def load_streaks_models_config(
    config_path: Optional[Path] = None,
) -> tuple[dict[str, StreaksModel], str]:
    """Load available detectStreaks models and default model key from config.json."""
    target = config_path if config_path is not None else STREAKS_CONFIG_PATH
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Invalid streaks model config in {target}: expected a JSON object.")

    raw_models = data.get("models")
    if not isinstance(raw_models, dict) or not raw_models:
        raise ValueError(f"Invalid streaks model config in {target}: 'models' must be a non-empty object.")

    models: dict[str, StreaksModel] = {}
    for key, entry in raw_models.items():
        if not isinstance(key, str) or not key or not isinstance(entry, dict):
            raise ValueError(f"Invalid model entry {key!r} in {target}.")
        label = entry.get("label")
        gpu = entry.get("gpu")
        cpu = entry.get("cpu")
        if not all(isinstance(v, str) and v for v in (label, gpu, cpu)):
            raise ValueError(
                f"Model {key!r} in {target} must define non-empty string 'label', 'gpu', and 'cpu' fields."
            )
        models[key] = StreaksModel(
            label=label,
            weights_path=_resolve_model_relative_path(gpu),
            openvino_path=_resolve_model_relative_path(cpu),
        )

    default_model = data.get("default")
    if not isinstance(default_model, str) or default_model not in models:
        raise ValueError(
            f"Invalid default model {default_model!r} in {target}: must match one of {tuple(models)}."
        )
    return models, default_model


STREAKS_MODELS, DEFAULT_STREAKS_MODEL = load_streaks_models_config()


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
    streaks_model: str = DEFAULT_STREAKS_MODEL
    conf_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD
    merge_threshold: float = DEFAULT_MERGE_THRESHOLD
    merge_method: str = DEFAULT_MERGE_METHOD


STARTRAILS_DEFAULTS: Final[StartrailsSettings] = StartrailsSettings()
