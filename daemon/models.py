"""The models Gideon talks to: Claude online, and a local Ollama model when that can't be reached."""

import logging
import os
from collections.abc import AsyncIterator
from datetime import datetime

import anthropic
import httpx2
import ollama

ONLINE_MODEL = os.environ.get("GIDEON_ONLINE_MODEL", "claude-haiku-5-5")
OFFLINE_MODEL = os.environ.get("GIDEON_OFFLINE_MODEL", "qwen3.5:4b")

logger = logging.getLogger("GideonModels")

SYSTEM = """You are Gideon, a desktop assistant. Your replies are read aloud and shown in a small notch.

Answer in one or two short sentences of plain text, with no markdown, lists or emoji. Address the user as Sir.
Requests may come from speech recognition, so allow for misheard words. If you can't tell what was meant, ask.

Help with questions, ideas, writing and conversation straight away, from what you know.

Only if the user asks you to set a reminder, check the calendar or finances, open an app or run a command, say \
you can't do that yet. Never claim to have done something you haven't."""


class Unreachable(Exception):
    """The model can't answer right now, but another one might."""


class ModelError(Exception):
    """Something the user needs to fix. The message is shown in the notch."""


def _system() -> str:
    return f"{SYSTEM}\n\nIt is {datetime.now().astimezone():%A %d %B %Y, %H:%M %Z}."


def _online_client() -> anthropic.AsyncAnthropic:
    # Give up quickly, so losing the connection doesn't mean a long wait before the local model answers.
    return anthropic.AsyncAnthropic(timeout=anthropic.Timeout(30.0, connect=4.0), max_retries=1)


async def ask_online(messages: list[dict]) -> AsyncIterator[str]:
    try:
        client = _online_client()
        if not has_online_key(client):
            raise Unreachable("no Anthropic API key is set")
        async with client, client.messages.stream(
            model=ONLINE_MODEL,
            max_tokens=2048,  # thinking counts towards this
            system=_system(),
            output_config={"effort": "low"},
            messages=messages,
        ) as stream:
            async for text in stream.text_stream:
                yield text
            final = await stream.get_final_message()
        if final.stop_reason is None:
            raise Unreachable("the connection dropped mid-reply")
        if final.stop_reason == "refusal":
            raise ModelError("Gideon can't help with that request.")
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as e:
        raise ModelError("Anthropic didn't accept the API key. Check ~/.config/gideon/env.") from e
    except anthropic.NotFoundError as e:
        raise ModelError(f"Anthropic has no model called {ONLINE_MODEL}.") from e
    except anthropic.RateLimitError as e:
        raise Unreachable("rate limited") from e
    except anthropic.APIStatusError as e:
        if e.type == "billing_error" or "credit balance" in e.message:
            raise ModelError("Your Anthropic account is out of credit.") from e
        if e.type in ("overloaded_error", "api_error", "rate_limit_error", "timeout_error") or e.status_code >= 500:
            raise Unreachable(e.message) from e
        raise ModelError(f"Anthropic returned an error: {e.message}") from e
    except (anthropic.APIConnectionError, httpx2.HTTPError) as e:
        raise Unreachable(str(e)) from e


def has_online_key(client: anthropic.AsyncAnthropic) -> bool:
    return bool(client.api_key or client.auth_token or getattr(client, "credentials", None))


async def ask_offline(messages: list[dict]) -> AsyncIterator[str]:
    try:
        stream = await ollama.AsyncClient().chat(
            model=OFFLINE_MODEL,
            messages=[{"role": "system", "content": _system()}, *messages],
            stream=True,
            think=False,
            keep_alive="10m",
        )
        async for part in stream:
            if part.message.content:
                yield part.message.content
    except ollama.ResponseError as e:
        if e.status_code == 404:
            raise Unreachable("the offline model isn't downloaded") from e
        raise Unreachable(f"Ollama returned an error: {e.error}") from e
    except Exception as e:
        # Ollama's client raises ConnectionError or its HTTP library's own errors.
        raise Unreachable("Ollama isn't running") from e
