"""Full-resolution, central-ROI focus metrics and configurable experimental gates."""
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path

import cv2
import numpy as np

from camera.camera_focus_test import sharpness


@dataclass(frozen=True)
class QualityConfig:
    # None deliberately means uncalibrated, never an invented OCR threshold.
    min_sharpness: float | None = None
    min_brightness: float = 40
    max_brightness: float = 215
    dark_pixel: int = 10
    bright_pixel: int = 245
    max_dark_fraction: float = .35
    max_bright_fraction: float = .35
    min_width: int = 2592
    min_height: int = 1944

    def __post_init__(self):
        values = asdict(self)
        if any(v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)) for v in values.values()):
            raise ValueError('Quality configuration must contain finite numbers')
        if self.min_sharpness is not None and self.min_sharpness <= 0:
            raise ValueError('min_sharpness must be positive or null')
        if not 0 <= self.min_brightness < self.max_brightness <= 255 or not 0 <= self.dark_pixel < self.bright_pixel <= 255:
            raise ValueError('Invalid brightness limits')
        if any(not 0 <= v <= 1 for v in (self.max_dark_fraction, self.max_bright_fraction)):
            raise ValueError('Invalid exposure fractions')
        if any(not isinstance(v, int) or v < 1 for v in (self.min_width, self.min_height)):
            raise ValueError('Invalid resolution limits')

    @classmethod
    def load(cls, path=None):
        return cls(**json.loads(Path(path).read_text())) if path else cls()


def evaluate(frame, config=None):
    config = config or QualityConfig()
    if frame is None or frame.ndim != 3 or frame.shape[2] != 3 or frame.dtype != np.uint8 or min(frame.shape[:2]) < 4:
        raise ValueError('Expected nonempty uint8 BGR image')
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    focus = sharpness(frame)  # Same central half and native resolution as focus test.
    brightness = float(gray.mean())
    dark = float(np.count_nonzero(gray <= config.dark_pixel) / gray.size)
    bright = float(np.count_nonzero(gray >= config.bright_pixel) / gray.size)
    checks = dict(sharpness=None if config.min_sharpness is None else focus >= config.min_sharpness,
                  brightness=config.min_brightness <= brightness <= config.max_brightness,
                  underexposure=dark <= config.max_dark_fraction,
                  overexposure=bright <= config.max_bright_fraction,
                  resolution=w >= config.min_width and h >= config.min_height)
    # Ranking utility only: no probability/accuracy claim. Prefer eligible frames,
    # then exposure-adjusted logarithmic sharpness. Raw metrics always retained.
    utility = math.log1p(focus) * max(0, 1-dark-bright) * (1-abs(brightness-127.5)/255)
    passed = False if False in checks.values() else None if None in checks.values() else True
    return dict(version='laplacian-central-v1', sharpness=focus, brightness=brightness,
                dark_fraction=dark, bright_fraction=bright, width=w, height=h,
                score=utility, checks=checks, passed=passed,
                calibration='uncalibrated' if config.min_sharpness is None else 'configured',
                thresholds=asdict(config))


def select(metrics):
    if not metrics:
        raise ValueError('No candidates')
    return max(range(len(metrics)), key=lambda i: (False not in metrics[i]['checks'].values(), metrics[i]['score'], -i))
