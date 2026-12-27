"""How agents recover on their own before a failure ever reaches the developer.

A rejected artifact, a cut-off answer or a busy model service is retried with a fresh conversation that says what went
wrong; failing tests are diagnosed and repaired again (see build.py). Only what a retry cannot change stops a run: a spent
budget, a missing or rejected API key, an account without credit, a refusal, or a request the diagnosis says cannot be done as written.
"""

from __future__ import annotations

import re
import time

from .providers.base import ProviderError

AUTO_RETRIES = 2  # fresh attempts of one agent step after its own repair round was rejected or the call failed
TRANSIENT_DELAYS = (8.0, 30.0)  # seconds to wait before retrying a busy or unreachable model service

TRANSIENT = re.compile(r"overloaded|rate.?limit|timed? ?out|timeout|connection|temporar|529|503|502|500|internal server", re.I)
FINAL = re.compile(r"budget reached|(CLAUDE|OPENAI)_API_KEY|declined", re.I)  # the key's name is in every providers.base.account_problem
CUT_OFF = re.compile(r"output limit", re.I)


def retryable(error: BaseException) -> bool:
    """A failure that a fresh attempt can plausibly get past."""
    from .workflow import ArtifactRejected  # workflow imports this module

    if isinstance(error, ArtifactRejected):
        return True
    if isinstance(error, ProviderError):
        text = str(error)
        return not FINAL.search(text) and bool(TRANSIENT.search(text) or CUT_OFF.search(text) or "valid JSON" in text or "no text" in text)
    return False


def transient(error: BaseException) -> bool:
    return isinstance(error, ProviderError) and bool(TRANSIENT.search(str(error))) and not FINAL.search(str(error))


def note(error: BaseException) -> str:
    """What the agent is told on its fresh attempt."""
    text = str(error)
    if CUT_OFF.search(text):
        return ("Your previous answer to this task was cut off because it was too long. Write the same content more compactly: "
                "short docstrings and comments, no repeated code, no long explanations in the message.")
    if transient(error):
        return ""
    return (f"Your previous answer to this task was rejected by the platform's checks ({text[:600]}). "
            "Read those errors and make sure this answer avoids them.")


def pause(error: BaseException, turn: int, sleep=time.sleep) -> None:
    """Back off before retrying a busy service; other failures retry at once."""
    if transient(error) and TRANSIENT_DELAYS:
        sleep(TRANSIENT_DELAYS[min(turn, len(TRANSIENT_DELAYS) - 1)])
