"""Stateful streaming sentence chunker and speech text sanitizer.

Pure Python standard library implementation that converts incremental LLM text
deltas into natural, TTS-ready spoken clauses:

- Emits immediately on strong Chinese/English sentence terminators while
  keeping trailing closing quotes/brackets attached to the sentence.
- Protects decimal numbers (``5.0``, ``12.5``, ``v3.0``), ellipses (``...``),
  and common abbreviations (``Dr.``, ``vs.``, ``e.g.``) from accidental splits,
  even when split across streaming delta boundaries.
- Uses a shorter opening-clause threshold (``first_clause_min_chars``) on weak
  punctuation (``，``, ``,``, ``；``, ``;``, ``、``) to reduce time-to-first-audio
  (TTFA), then switches to a longer ``soft_split_chars`` threshold so mid-reply
  sentences retain natural prosody.
- Enforces a ``hard_split_chars`` safety valve for punctuation-free run-ons.
- Strips stray Markdown formatting and skips punctuation-only chunks so the TTS
  provider is never billed for silent noise.
"""

from __future__ import annotations

import math
import re
import unicodedata

DEFAULT_FIRST_CLAUSE_MIN_CHARS = 24
DEFAULT_SOFT_SPLIT_CHARS = 28
DEFAULT_HARD_SPLIT_CHARS = 60
# Weight applied to non-CJK characters when measuring clause length against
# CJK-calibrated thresholds: 24 / 0.45 ~= 53 ASCII chars (~9-10 English words),
# 28 / 0.45 ~= 62 ASCII chars (~11-12 words), 60 / 0.45 ~= 133 ASCII chars.
DEFAULT_NON_CJK_CHAR_WEIGHT = 0.45

_STRONG_TERMINATORS = frozenset("。！？!?\n…")
_WEAK_TERMINATORS = frozenset("，,；;、")
_CLOSING_WRAPPERS = frozenset("”’」』》）】)]}\"'")
_CLOSING_ONLY_WRAPPERS = frozenset("”’」』》）】)]}")
_STRAY_LEADING_AFTER_SPLIT = (
    _CLOSING_ONLY_WRAPPERS | (_STRONG_TERMINATORS - {"\n"}) | _WEAK_TERMINATORS
)
_PAIRED_WRAPPERS: dict[str, str] = {
    "“": "”",
    "‘": "’",
    "「": "」",
    "『": "』",
    "《": "》",
    "（": "）",
    "【": "】",
    "(": ")",
    "[": "]",
    "{": "}",
}
_COMMON_ABBREVIATIONS = frozenset(
    {
        "mr",
        "mrs",
        "ms",
        "dr",
        "prof",
        "sr",
        "jr",
        "vs",
        "etc",
        "e.g",
        "i.e",
        "st",
        "no",
        "vol",
        "fig",
        "approx",
    }
)

_MARKDOWN_FENCE_PATTERN = re.compile(r"```[A-Za-z0-9_-]*")
_MARKDOWN_LINK_PATTERN = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MARKDOWN_TABLE_SEPARATOR_PATTERN = re.compile(
    r"(?m)^[ \t]*\|?(?:[ \t]*:?-{3,}:?[ \t]*\|)+[ \t]*:?-{3,}:?[ \t]*\|?[ \t]*$"
)
_MARKDOWN_LINE_PREFIX_PATTERN = re.compile(
    r"(?m)^[ \t]*(?:#{1,6}[ \t]+|[-*+•][ \t]+|>[ \t]*)"
)
_MARKDOWN_INLINE_MARKER_PATTERN = re.compile(r"\*\*|__|~~|`")
_MARKDOWN_SINGLE_ASTERISK_PATTERN = re.compile(r"\*")
_FILE_EXTENSION_PATTERN = re.compile(
    r"(?<=[A-Za-z0-9_-])\.(?:md|json|py|tsx?|jsx?|txt|log|ya?ml|toml|cfg|ini|csv)\b",
    re.IGNORECASE,
)
_NON_NUMERIC_SLASH_PATTERN = re.compile(r"(?<!\d)/|/(?!\d)")
_BACKSLASH_OR_UNDERSCORE_OR_PIPE_PATTERN = re.compile(r"[\\_|]")
_TRAILING_WEAK_PUNCTUATION = "，,、；;：: \t"
_WHITESPACE_COLLAPSE_PATTERN = re.compile(r"\s+")


def _is_speakable_character(character: str) -> bool:
    """Return ``True`` for any Unicode letter or numeric character."""
    category = unicodedata.category(character)
    return bool(category) and category[0] in ("L", "N")


def _has_speakable_content(text: str) -> bool:
    return any(_is_speakable_character(character) for character in text)


def _is_cjk_character(character: str) -> bool:
    code_point = ord(character)
    return (
        0x4E00 <= code_point <= 0x9FFF
        or 0x3400 <= code_point <= 0x4DBF
        or 0x3040 <= code_point <= 0x30FF
        or 0xAC00 <= code_point <= 0xD7AF
    )


def _is_cjk_or_fullwidth_character(character: str) -> bool:
    code_point = ord(character)
    return (
        _is_cjk_character(character)
        or 0x3000 <= code_point <= 0x303F
        or 0xFF00 <= code_point <= 0xFFEF
    )


def _effective_speech_length(
    text: str,
    *,
    non_cjk_char_weight: float = DEFAULT_NON_CJK_CHAR_WEIGHT,
) -> float:
    """Measure spoken clause length normalized across CJK and Latin scripts.

    CJK characters count as ``1.0`` unit each while Latin/ASCII characters count
    as ``non_cjk_char_weight`` (default ``0.45``) so English sentences are not
    chopped mid-phrase at CJK character thresholds.
    """
    total = 0.0
    for character in text:
        if _is_cjk_or_fullwidth_character(character):
            total += 1.0
        else:
            total += non_cjk_char_weight
    return total


def _is_ascii_digit(character: str) -> bool:
    return "0" <= character <= "9"


def _is_ascii_alnum(character: str) -> bool:
    return (
        "0" <= character <= "9"
        or "A" <= character <= "Z"
        or "a" <= character <= "z"
    )


def _has_unclosed_opening_wrapper(segment: str) -> bool:
    """Return ``True`` if ``segment`` contains an unmatched opening quote or bracket."""
    for opener, closer in _PAIRED_WRAPPERS.items():
        if segment.count(opener) > segment.count(closer):
            return True
    if segment.count('"') % 2 == 1:
        return True
    return False


def _extract_ascii_token_before(text: str, period_index: int) -> str:
    """Extract the contiguous ASCII letter/dot token immediately preceding ``period_index``."""
    token_start = period_index
    while token_start > 0:
        character = text[token_start - 1]
        if ("A" <= character <= "Z") or ("a" <= character <= "z") or character == ".":
            token_start -= 1
        else:
            break
    return text[token_start:period_index].strip(".")


def sanitize_text_for_speech(text: str) -> str:
    """Strip Markdown/code artifacts, trim dangling weak punctuation, and reject noise.

    Returns an empty string if the cleaned text contains no speakable letters or
    numbers (for example ``""``, ``"..."``, or ``"   "``).
    """
    if not text:
        return ""
    cleaned_text = _MARKDOWN_FENCE_PATTERN.sub("", text)
    cleaned_text = _MARKDOWN_LINK_PATTERN.sub(r"\1", cleaned_text)
    cleaned_text = _MARKDOWN_TABLE_SEPARATOR_PATTERN.sub(" ", cleaned_text)
    cleaned_text = _MARKDOWN_LINE_PREFIX_PATTERN.sub("", cleaned_text)
    cleaned_text = _MARKDOWN_INLINE_MARKER_PATTERN.sub("", cleaned_text)
    cleaned_text = _MARKDOWN_SINGLE_ASTERISK_PATTERN.sub("", cleaned_text)
    cleaned_text = _FILE_EXTENSION_PATTERN.sub("", cleaned_text)
    cleaned_text = _NON_NUMERIC_SLASH_PATTERN.sub(" ", cleaned_text)
    cleaned_text = _BACKSLASH_OR_UNDERSCORE_OR_PIPE_PATTERN.sub(" ", cleaned_text)
    cleaned_text = _WHITESPACE_COLLAPSE_PATTERN.sub(" ", cleaned_text).strip()
    cleaned_text = cleaned_text.rstrip(_TRAILING_WEAK_PUNCTUATION)
    if not cleaned_text or not _has_speakable_content(cleaned_text):
        return ""
    return cleaned_text


def _validate_threshold(value: int, *, parameter_name: str, minimum: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(
            f"{parameter_name} must be an integer >= {minimum} (got {value!r})."
        )


class SentenceChunker:
    """Incremental text buffer that splits streamed LLM deltas into spoken clauses."""

    def __init__(
        self,
        *,
        first_clause_min_chars: int = DEFAULT_FIRST_CLAUSE_MIN_CHARS,
        soft_split_chars: int = DEFAULT_SOFT_SPLIT_CHARS,
        hard_split_chars: int = DEFAULT_HARD_SPLIT_CHARS,
        non_cjk_char_weight: float = DEFAULT_NON_CJK_CHAR_WEIGHT,
    ) -> None:
        _validate_threshold(
            first_clause_min_chars,
            parameter_name="first_clause_min_chars",
            minimum=1,
        )
        _validate_threshold(
            soft_split_chars,
            parameter_name="soft_split_chars",
            minimum=first_clause_min_chars,
        )
        _validate_threshold(
            hard_split_chars,
            parameter_name="hard_split_chars",
            minimum=soft_split_chars,
        )
        if (
            isinstance(non_cjk_char_weight, bool)
            or not isinstance(non_cjk_char_weight, (int, float))
            or not math.isfinite(float(non_cjk_char_weight))
            or not (0.0 < float(non_cjk_char_weight) <= 1.0)
        ):
            raise ValueError(
                "non_cjk_char_weight must be a finite number in (0.0, 1.0] "
                f"(got {non_cjk_char_weight!r})."
            )
        self._first_clause_min_chars = first_clause_min_chars
        self._soft_split_chars = soft_split_chars
        self._hard_split_chars = hard_split_chars
        self._non_cjk_char_weight = float(non_cjk_char_weight)
        self._buffer: str = ""
        self._has_emitted_sentence: bool = False
        self._just_split: bool = False

    @property
    def first_clause_min_chars(self) -> int:
        return self._first_clause_min_chars

    @property
    def soft_split_chars(self) -> int:
        return self._soft_split_chars

    @property
    def hard_split_chars(self) -> int:
        return self._hard_split_chars

    @property
    def pending_text(self) -> str:
        """Un-emitted text currently buffered while awaiting a split boundary."""
        return self._buffer

    @property
    def has_emitted_sentence(self) -> bool:
        """Whether at least one speakable clause has been emitted in the active reply."""
        return self._has_emitted_sentence

    def reset(self) -> None:
        """Discard any partial buffered text and reset per-reply state."""
        self._buffer = ""
        self._has_emitted_sentence = False
        self._just_split = False

    def push_delta(self, delta_text: str) -> list[str]:
        """Append a streamed text delta and return any newly completed spoken clauses."""
        if not delta_text:
            return []
        self._buffer += delta_text
        return self._extract_ready_sentences(is_final=False)

    def flush(self) -> list[str]:
        """Emit any remaining buffered text at the end of a reply and reset state."""
        if not self._buffer:
            self._has_emitted_sentence = False
            self._just_split = False
            return []
        emitted_sentences = self._extract_ready_sentences(is_final=True)
        if self._buffer:
            cleaned_tail = sanitize_text_for_speech(self._buffer)
            if cleaned_tail:
                emitted_sentences.append(cleaned_tail)
        self._buffer = ""
        self._has_emitted_sentence = False
        self._just_split = False
        return emitted_sentences

    def _strip_leading_post_split_artifacts(self) -> None:
        """Trim leading whitespace and stray closing/terminator characters right after a split."""
        if not self._just_split or not self._buffer:
            return
        strip_index = 0
        buffer_length = len(self._buffer)
        while strip_index < buffer_length:
            character = self._buffer[strip_index]
            if character.isspace() or character in _STRAY_LEADING_AFTER_SPLIT:
                strip_index += 1
            else:
                self._just_split = False
                break
        if strip_index > 0:
            self._buffer = self._buffer[strip_index:]

    def _consume_trailing_punctuation(self, start_index: int) -> int:
        """Advance past consecutive strong terminators and closing quotes/brackets."""
        buffer_length = len(self._buffer)
        cursor = start_index
        while cursor < buffer_length and self._buffer[cursor] in _STRONG_TERMINATORS:
            cursor += 1
        while cursor < buffer_length and self._buffer[cursor] in _CLOSING_WRAPPERS:
            cursor += 1
        return cursor

    def _evaluate_period_split(self, period_index: int, *, is_final: bool) -> int | None:
        """Return ``split_end`` if the ``.`` at ``period_index`` ends a sentence, else ``None``."""
        buffer_length = len(self._buffer)
        previous_character = self._buffer[period_index - 1] if period_index > 0 else ""

        # Reject ellipses ("..", "...") on the left side immediately.
        if previous_character == ".":
            return None

        # When "." is the last buffered character during streaming, wait for the
        # next delta so we can tell "5." + "0" or "." + ".." apart from a real stop.
        if period_index + 1 >= buffer_length:
            if not is_final:
                return None
            return self._confirm_period_boundary(period_index, split_end=period_index + 1)

        next_character = self._buffer[period_index + 1]

        # Ellipsis ("...") or decimal/version ("5.0", "v3.0") or domain ("openrouter.ai").
        if next_character == "." or _is_ascii_alnum(next_character):
            return None

        # Consume any closing quotes/brackets attached right after the period.
        cursor = period_index + 1
        while cursor < buffer_length and self._buffer[cursor] in _CLOSING_WRAPPERS:
            cursor += 1

        if cursor >= buffer_length:
            if not is_final:
                return None
            return self._confirm_period_boundary(period_index, split_end=cursor)

        following_character = self._buffer[cursor]
        if following_character.isspace() or _is_cjk_character(following_character):
            return self._confirm_period_boundary(period_index, split_end=cursor)

        return None

    def _confirm_period_boundary(self, period_index: int, *, split_end: int) -> int | None:
        """Filter out abbreviations (``Dr.``, ``e.g.``) and bare numbered markers (``1.``)."""
        prefix_text = self._buffer[:period_index].strip()
        if not prefix_text:
            return None
        # Do not split bare list numbering such as "1. 先买蓝鸟".
        if all(_is_ascii_digit(character) for character in prefix_text):
            return None
        token_before_period = _extract_ascii_token_before(self._buffer, period_index)
        if token_before_period.lower() in _COMMON_ABBREVIATIONS:
            return None
        return split_end

    def _evaluate_weak_terminator_split(
        self, punctuation_index: int, *, is_final: bool
    ) -> int | None:
        """Return ``split_end`` if weak punctuation meets the current length threshold."""
        character = self._buffer[punctuation_index]
        buffer_length = len(self._buffer)
        previous_character = (
            self._buffer[punctuation_index - 1] if punctuation_index > 0 else ""
        )

        # Protect numeric thousand separators such as "1,000".
        if character == "," and _is_ascii_digit(previous_character):
            if punctuation_index + 1 >= buffer_length:
                if not is_final:
                    return None
            elif _is_ascii_digit(self._buffer[punctuation_index + 1]):
                return None

        split_end = punctuation_index + 1
        while split_end < buffer_length and self._buffer[split_end] in _CLOSING_WRAPPERS:
            split_end += 1

        cleaned_candidate = sanitize_text_for_speech(self._buffer[:split_end])
        if not cleaned_candidate:
            return None

        threshold = (
            self._first_clause_min_chars
            if not self._has_emitted_sentence
            else self._soft_split_chars
        )
        effective_length = _effective_speech_length(
            cleaned_candidate,
            non_cjk_char_weight=self._non_cjk_char_weight,
        )
        if effective_length >= threshold:
            return split_end
        return None

    def _find_hard_split_index(self) -> int:
        """Choose the cleanest fallback cut index when buffer exceeds ``hard_split_chars``."""
        buffer_length = len(self._buffer)
        maximum_index = min(self._hard_split_chars, buffer_length)

        # Expand the search window until cleaned effective length reaches
        # hard_split_chars (handles Markdown prefixes and English Latin text).
        while (
            maximum_index < buffer_length
            and _effective_speech_length(
                sanitize_text_for_speech(self._buffer[:maximum_index]),
                non_cjk_char_weight=self._non_cjk_char_weight,
            )
            < self._hard_split_chars
        ):
            maximum_index += 1

        # 1. Prefer the last weak terminator inside the window (skip numeric commas like 1,000).
        for candidate_index in range(maximum_index - 1, 0, -1):
            if self._buffer[candidate_index] in _WEAK_TERMINATORS:
                if (
                    self._buffer[candidate_index] == ","
                    and candidate_index + 1 < buffer_length
                    and _is_ascii_digit(self._buffer[candidate_index - 1])
                    and _is_ascii_digit(self._buffer[candidate_index + 1])
                ):
                    continue
                split_end = candidate_index + 1
                if sanitize_text_for_speech(self._buffer[:split_end]):
                    return split_end

        # 2. Otherwise prefer the last whitespace in the second half of the window.
        minimum_space_index = max(1, maximum_index // 2)
        for candidate_index in range(maximum_index - 1, minimum_space_index - 1, -1):
            if self._buffer[candidate_index].isspace():
                if sanitize_text_for_speech(self._buffer[:candidate_index]):
                    return candidate_index + 1

        # 3. Avoid slicing mid-ASCII-word/number when cutting pure run-on text.
        if (
            maximum_index < buffer_length
            and _is_ascii_alnum(self._buffer[maximum_index - 1])
            and _is_ascii_alnum(self._buffer[maximum_index])
        ):
            word_boundary = maximum_index - 1
            while word_boundary > minimum_space_index and _is_ascii_alnum(
                self._buffer[word_boundary - 1]
            ):
                word_boundary -= 1
            if word_boundary > minimum_space_index and sanitize_text_for_speech(
                self._buffer[:word_boundary]
            ):
                return word_boundary

        return max(1, maximum_index)

    def _extract_ready_sentences(self, *, is_final: bool) -> list[str]:
        """Scan ``self._buffer`` and extract all ready spoken clauses in order."""
        emitted_sentences: list[str] = []

        while self._buffer:
            self._strip_leading_post_split_artifacts()
            if not self._buffer:
                break

            split_end: int | None = None
            buffer_length = len(self._buffer)
            scan_index = 0

            while scan_index < buffer_length:
                character = self._buffer[scan_index]

                if character in _STRONG_TERMINATORS:
                    candidate_end = self._consume_trailing_punctuation(scan_index + 1)
                    # Wait one character if a non-newline strong terminator run sits
                    # at the end of the buffer inside an unclosed quote/bracket so a
                    # streaming closing quote like '”' attaches to this sentence.
                    if (
                        character != "\n"
                        and not is_final
                        and candidate_end == buffer_length
                        and _has_unclosed_opening_wrapper(self._buffer[:candidate_end])
                    ):
                        break
                    split_end = candidate_end
                    break

                if character == ".":
                    split_end = self._evaluate_period_split(
                        scan_index, is_final=is_final
                    )
                    if split_end is not None:
                        break

                if character in _WEAK_TERMINATORS:
                    split_end = self._evaluate_weak_terminator_split(
                        scan_index, is_final=is_final
                    )
                    if split_end is not None:
                        break

                scan_index += 1

            if split_end is None:
                cleaned_buffer = sanitize_text_for_speech(self._buffer)
                if (
                    _effective_speech_length(
                        cleaned_buffer,
                        non_cjk_char_weight=self._non_cjk_char_weight,
                    )
                    >= self._hard_split_chars
                ):
                    split_end = self._find_hard_split_index()

            if split_end is None:
                break

            candidate_text = self._buffer[:split_end]
            self._buffer = self._buffer[split_end:]
            self._just_split = True

            cleaned_sentence = sanitize_text_for_speech(candidate_text)
            if cleaned_sentence:
                emitted_sentences.append(cleaned_sentence)
                self._has_emitted_sentence = True

        return emitted_sentences
