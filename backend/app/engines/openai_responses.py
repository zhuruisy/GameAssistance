"""Engine that talks to OpenAI models through the official SDK's Responses API."""

import time

import openai
from openai import OpenAI

from app.config import load_settings

CHECK_PROMPT = "A player is about to start a game. Wish them luck in one short sentence."


def create_client(api_key: str) -> OpenAI:
    """Return an OpenAI client that uses ``api_key``."""
    return OpenAI(api_key=api_key)


def check_connection() -> None:
    """Send one short text request and print the reply, the time and the tokens."""
    settings = load_settings()
    client = create_client(settings.openai_api_key.get_secret_value())

    print(f"Asking {settings.openai_model}: {CHECK_PROMPT}")
    started = time.perf_counter()
    try:
        response = client.responses.create(
            model=settings.openai_model,
            input=CHECK_PROMPT,
            store=False,
        )
    except openai.AuthenticationError:
        # OpenAI's own message for this error repeats part of the key, so it
        # is replaced with ours.
        raise SystemExit("OpenAI rejected the API key. Check OPENAI_API_KEY in .env.")
    elapsed = time.perf_counter() - started

    usage = response.usage
    print(f"Reply: {response.output_text}")
    print(f"Model: {response.model}")
    print(f"Time: {elapsed:.1f} s")
    print(
        f"Tokens: {usage.input_tokens} in, {usage.output_tokens} out "
        f"({usage.output_tokens_details.reasoning_tokens} of them reasoning)"
    )


if __name__ == "__main__":
    check_connection()
