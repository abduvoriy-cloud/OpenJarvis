"""Local-first visual input contracts, capture, memory, and analysis."""

from openjarvis.vision.capture import (
    CameraInfo,
    CapturedImage,
    VisionCaptureError,
    capture_camera,
    capture_screen,
    get_screen_capability,
    list_cameras,
    load_image_file,
)
from openjarvis.vision.inputs import (
    ImageInput,
    VisionInputError,
    VisionRequest,
    detect_image_type,
)
from openjarvis.vision.observations import (
    ObservationStoreError,
    VisualObservationStore,
    link_observation_to_memory,
)
from openjarvis.vision.ocr import (
    empty_ocr,
    normalize_ocr,
    ocr_image,
    ocr_image_bytes,
    ocr_languages,
    ocr_text,
)
from openjarvis.vision.provider import (
    LocalEngineVisionProvider,
    VisionInferenceError,
    VisionResult,
    VisionUnavailableError,
)
from openjarvis.vision.service import (
    VisionObservationNotFound,
    VisionObservationResult,
    VisionService,
)

__all__ = [
    "CameraInfo",
    "CapturedImage",
    "ImageInput",
    "LocalEngineVisionProvider",
    "ObservationStoreError",
    "VisionCaptureError",
    "VisionInferenceError",
    "VisionInputError",
    "VisionObservationNotFound",
    "VisionObservationResult",
    "VisionRequest",
    "VisionResult",
    "VisionService",
    "VisionUnavailableError",
    "VisualObservationStore",
    "capture_camera",
    "capture_screen",
    "detect_image_type",
    "empty_ocr",
    "get_screen_capability",
    "link_observation_to_memory",
    "list_cameras",
    "load_image_file",
    "normalize_ocr",
    "ocr_image",
    "ocr_image_bytes",
    "ocr_languages",
    "ocr_text",
]
