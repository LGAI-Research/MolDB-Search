"""agent: the multi-turn tool-use loop, with self-correction, answer grounding and clarification.

Public API:
  load_model          : load the Gemma-4 pipeline
  Chat                : a multi-turn tool-use session (send/history/clear)
  build_system_prompt : assemble the system prompt
  parse_tool_use      : parse a tool_use action out of the model's output
"""

from __future__ import annotations

from .chat import Chat
from .model import load_model
from .parsing import parse_clarify, parse_tool_use
from .prompt import build_system_prompt

__all__ = ["load_model", "Chat", "build_system_prompt", "parse_tool_use", "parse_clarify"]
