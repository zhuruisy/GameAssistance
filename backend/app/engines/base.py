"""Provider-agnostic async interface and shared types for model engines.

Every engine (direct Gemini SDK, direct OpenAI SDK, or a future agent
framework) implements the narrow ``Engine`` protocol defined here:

- **Stateless:** conversation history is owned by the caller (``session``) and
  passed in via ``EngineRequest.history`` on every call. Engines keep no
  server-side or in-memory conversation state, so switching engines never loses
  context and old screenshots are never replayed.
- **Provider-neutral:** provider-specific knobs such as Gemini's
  ``media_resolution`` / ``thinking_level`` or OpenAI's ``detail`` /
  ``reasoning.effort`` stay hidden inside each engine module. Callers only ask
  for a ``tier`` (``"fast"`` for everyday companion tasks, ``"strong"`` for
  complex analysis, ``"utility"`` for lightweight extraction/background tasks).
- **Async streaming:** ``stream()`` yields ``TextDelta`` chunks as they arrive
  and finishes with one ``ReplyDone`` event carrying timings and token counts.
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Literal, Protocol

Tier = Literal["fast", "strong", "utility"]


class EngineError(Exception):
    """A model call failed. The message is safe to show to the user."""


@dataclass(frozen=True)
class Turn:
    """One past message in the conversation history.

    History is text-only by design: replaying old screenshots on every turn
    would repeatedly bill every previous frame.
    """

    role: Literal["user", "assistant"]
    text: str


@dataclass
class EngineRequest:
    """Everything an engine needs for one stateless model call."""

    instructions: str
    text: str
    history: list[Turn] = field(default_factory=list)
    images: list[bytes] = field(default_factory=list)
    mime_type: str = "image/jpeg"
    tier: Tier = "fast"


@dataclass
class ReplyResult:
    """One completed model call: text, exact model version, timings, and tokens.

    ``output_tokens`` includes reasoning/thinking tokens because both Gemini
    and OpenAI bill them at the output token rate.
    """

    text: str
    model: str
    ttft_s: float | None
    total_s: float
    input_tokens: int
    output_tokens: int
    reasoning_tokens: int
    cached_tokens: int = 0
    cache_write_tokens: int = 0
    image_tokens: int = 0


@dataclass(frozen=True)
class TextDelta:
    """One streamed piece of visible reply text."""

    text: str


@dataclass(frozen=True)
class ReplyDone:
    """Final event of a stream, carrying the full ``ReplyResult``."""

    result: ReplyResult


EngineEvent = TextDelta | ReplyDone


class Engine(Protocol):
    """Stateless async model engine."""

    def stream(self, request: EngineRequest) -> AsyncIterator[EngineEvent]:
        """Yield ``TextDelta`` chunks as they arrive, ending with ``ReplyDone``."""
        ...

    async def aclose(self) -> None:
        """Release underlying HTTP clients or background resources."""
        ...


async def collect_stream(
    events: AsyncIterator[EngineEvent],
    *,
    on_text_delta: Callable[[str], None] | None = None,
) -> ReplyResult:
    """Consume an engine stream, forwarding text chunks and returning ``ReplyResult``."""
    done: ReplyResult | None = None
    async for event in events:
        if isinstance(event, TextDelta):
            if on_text_delta is not None:
                on_text_delta(event.text)
        elif isinstance(event, ReplyDone):
            done = event.result
    if done is None:
        raise EngineError("Engine stream ended without a final ReplyDone event.")
    return done
