"""Hybrid Vietnamese Image OCR & Chat Screenshot Reader (Offline AsterNet MIT ONNX + optional Gemini/OpenAI Vision)."""
from app.ocr.image_reader import (
    ImageOCRResult,
    combine_caption_and_ocr,
    read_image_text,
    read_images_text,
    should_auto_ocr,
)

__all__ = [
    "ImageOCRResult",
    "combine_caption_and_ocr",
    "read_image_text",
    "read_images_text",
    "should_auto_ocr",
]
