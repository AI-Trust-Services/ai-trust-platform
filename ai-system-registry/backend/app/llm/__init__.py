"""LLM abstraction layer for AI-assisted registration.

Public surface:
  - ``chat`` — Thalamus inference call with a uniform return shape.
  - ``parse_json_response`` / ``LLMParseError`` — JSON parsing with repair retry.
  - ``PromptTemplateError`` — raised when a prompt template is missing or a required variable is unset.
"""

from app.llm.client import THALAMUS_MODEL, THALAMUS_VISION_MODEL, chat
from app.llm.parsing import LLMParseError, parse_json_response
from app.llm.templates import PromptTemplateError, render_template

__all__ = [
    "chat",
    "THALAMUS_MODEL",
    "THALAMUS_VISION_MODEL",
    "parse_json_response",
    "LLMParseError",
    "PromptTemplateError",
    "render_template",
]
