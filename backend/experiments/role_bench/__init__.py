"""Multi-role benchmark suite comparing Gemini Decision models and generative LLMs.

Evaluates both Decisions API models (``gemini-decision-1``, ``gemini-decision-2``)
and generative Gemini LLMs across five real assistant roles:

1. ``routing`` — Watch-Loop gatekeeper, anti-anchoring, silence, A/B memory flip.
2. ``grounding`` — Closed-set visual fact-checking & spatial grounding.
3. ``temporal_diff`` — Two-frame chronological causality & change detection.
4. ``state_extract`` — Open-ended structured JSON game-state extraction (LLMs).
5. ``assistant_gen`` — Companion commentary & state-aware strategy advice (LLMs).

Run from the repository root::

    uv --directory backend run python -m experiments.role_bench --dry-run
    uv --directory backend run python -m experiments.role_bench
"""
