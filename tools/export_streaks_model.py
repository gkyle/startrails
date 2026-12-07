"""Export a bundled streak detector to its dynamic FP16 OpenVINO variant."""

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from build.model_metadata import audit_model_metadata, sanitize_checkpoint_metadata
from startrails.lib.startrails.defaults import STARTRAILS_DEFAULTS, STREAKS_MODELS, STREAKS_TILE_SIZE


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=STREAKS_MODELS, default=STARTRAILS_DEFAULTS.streaks_model)
    args = parser.parse_args()
    from ultralytics import YOLO

    selected = STREAKS_MODELS[args.model]
    checkpoint = ROOT / "models" / selected.weights_path
    sanitize_checkpoint_metadata(checkpoint)
    audit_model_metadata([checkpoint])
    model = YOLO(checkpoint, task="obb")
    model.model.args["data"] = None

    def public_metadata(exporter):
        exporter.metadata["description"] = f"StarTrails {selected.label} oriented bounding-box detector"

    model.add_callback("on_export_start", public_metadata)
    result = model.export(format="openvino", imgsz=STREAKS_TILE_SIZE, dynamic=True, batch=1, quantize=16, device="cpu")
    audit_model_metadata(path for path in Path(result).rglob("*") if path.is_file())


if __name__ == "__main__":
    main()
