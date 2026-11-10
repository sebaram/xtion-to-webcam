"""Turn 16-bit millimetre depth into a colour image."""
import numpy as np


def colorize_depth(depth_mm: np.ndarray, near: int = 500, far: int = 4500) -> np.ndarray:
    """Map near..far metres to a blue-green-red ramp; invalid (0) pixels stay black."""
    n = np.clip((depth_mm.astype(np.float32) - near) / (far - near), 0.0, 1.0)
    rgb = np.stack([np.clip(1.5 - abs(4 * n - 3), 0, 1),
                    np.clip(1.5 - abs(4 * n - 2), 0, 1),
                    np.clip(1.5 - abs(4 * n - 1), 0, 1)], axis=-1)
    rgb[depth_mm == 0] = 0
    return (rgb * 255).astype(np.uint8)
