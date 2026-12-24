"""Validated visual request data; decoding and preprocessing stay bounded."""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Sequence

from openjarvis.core.types import Message

MAX_IMAGE_BYTES = 12 * 1024 * 1024
MAX_REQUEST_IMAGE_BYTES = 24 * 1024 * 1024
MAX_IMAGES_PER_REQUEST = 4


class VisionInputError(ValueError):
    """An image is malformed, unsupported, or exceeds a safe input limit."""


def detect_image_type(data: bytes) -> str:
    """Return a MIME type from a known image signature; never trust file suffixes."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"BM"):
        return "image/bmp"
    raise VisionInputError(
        "unsupported image data; expected PNG, JPEG, GIF, WebP, or BMP"
    )


@dataclass(frozen=True, slots=True)
class ImageInput:
    """Image bytes normalized to base64 after signature and size validation."""

    data_base64: str
    mime_type: str
    size_bytes: int
    source_name: str = ""

    @classmethod
    def from_bytes(cls, data: bytes, *, source_name: str = "") -> "ImageInput":
        if not isinstance(data, bytes) or not data:
            raise VisionInputError("image is empty")
        if len(data) > MAX_IMAGE_BYTES:
            raise VisionInputError(f"image exceeds {MAX_IMAGE_BYTES} byte limit")
        mime_type = detect_image_type(data)
        # Keep only a basename; absolute paths and directory names are not
        # forwarded to a provider or included in result metadata.
        safe_name = PurePath(source_name).name[:128] if source_name else ""
        return cls(
            data_base64=base64.b64encode(data).decode("ascii"),
            mime_type=mime_type,
            size_bytes=len(data),
            source_name=safe_name,
        )

    @classmethod
    def from_base64(cls, value: str, *, source_name: str = "") -> "ImageInput":
        if not isinstance(value, str) or not value:
            raise VisionInputError("image is empty")
        max_encoded_bytes = 4 * ((MAX_IMAGE_BYTES + 2) // 3)
        if len(value) > max_encoded_bytes:
            raise VisionInputError(f"image exceeds {MAX_IMAGE_BYTES} byte limit")
        try:
            data = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise VisionInputError("image is not valid base64") from exc
        return cls.from_bytes(data, source_name=source_name)


@dataclass(frozen=True, slots=True)
class VisionRequest:
    """A bounded prompt and image set with optional text-only history."""

    prompt: str
    images: Sequence[ImageInput]
    history: Sequence[Message] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not isinstance(self.prompt, str) or not self.prompt.strip():
            raise VisionInputError("visual request prompt must not be empty")
        if not isinstance(self.images, Sequence) or isinstance(
            self.images, (str, bytes)
        ):
            raise VisionInputError("images must be a sequence of validated images")
        if not self.images or len(self.images) > MAX_IMAGES_PER_REQUEST:
            raise VisionInputError(
                f"provide between 1 and {MAX_IMAGES_PER_REQUEST} images"
            )
        validated_images = []
        for image in self.images:
            if not isinstance(image, ImageInput):
                raise VisionInputError("images must be validated ImageInput values")
            validated = ImageInput.from_base64(
                image.data_base64, source_name=image.source_name
            )
            if (
                validated.size_bytes != image.size_bytes
                or validated.mime_type != image.mime_type
            ):
                raise VisionInputError(
                    "image metadata does not match its encoded bytes"
                )
            validated_images.append(validated)
        object.__setattr__(self, "images", tuple(validated_images))
        if not isinstance(self.history, Sequence) or isinstance(
            self.history, (str, bytes)
        ):
            raise VisionInputError("history must be a sequence of text messages")
        if any(not isinstance(message, Message) for message in self.history):
            raise VisionInputError("history must contain Message values")
        object.__setattr__(self, "history", tuple(self.history))
        total = sum(image.size_bytes for image in validated_images)
        if total > MAX_REQUEST_IMAGE_BYTES:
            raise VisionInputError(
                f"combined images exceed {MAX_REQUEST_IMAGE_BYTES} byte limit"
            )
        if any(message.images for message in self.history):
            raise VisionInputError("history must contain text messages only")
