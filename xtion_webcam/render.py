"""Turn 16-bit depth / IR frames into RGB images for the webcam."""
import numpy as np


def colorize_depth(depth_mm: np.ndarray, near: int = 500, far: int = 4500) -> np.ndarray:
    """Map near..far metres to a blue-green-red ramp; invalid (0) pixels stay black."""
    n = np.clip((depth_mm.astype(np.float32) - near) / (far - near), 0.0, 1.0)
    rgb = np.stack([np.clip(1.5 - abs(4 * n - 3), 0, 1),
                    np.clip(1.5 - abs(4 * n - 2), 0, 1),
                    np.clip(1.5 - abs(4 * n - 1), 0, 1)], axis=-1)
    rgb[depth_mm == 0] = 0
    return (rgb * 255).astype(np.uint8)


def ir_to_rgb(ir: np.ndarray) -> np.ndarray:
    """10-bit IR to grey with auto gain: the 99th percentile maps to white, and a
    square-root curve lifts the scene, which the projector's bright speckles
    would otherwise leave dark (linear gain gave a mean of ~20 of 255)."""
    top = max(float(np.percentile(ir[::4, ::4], 99)), 1.0)
    n = np.clip(ir.astype(np.float32) / top, 0.0, 1.0)
    grey = (np.sqrt(n) * 255).astype(np.uint8)
    return np.repeat(grey[:, :, None], 3, axis=2)


def to_rgb(source: str, frame: np.ndarray) -> np.ndarray:
    if source == "depth":
        return colorize_depth(frame)
    if source == "ir":
        return ir_to_rgb(frame)
    return frame
