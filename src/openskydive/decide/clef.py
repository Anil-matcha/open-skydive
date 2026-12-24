"""Cloudflare Clef decision models on Workers AI. No network access until decide().

`clef[:<model>]`, model one of clef-flash (default), clef, clef-2, clef-omni.
POST /accounts/<id>/ai/run/@cf/cloudflare/<model> with the same typed questions
as the Gemini Decisions adapter. Needs CLOUDFLARE_ACCOUNT_ID and an API token
with Workers AI permission (CLOUDFLARE_API_TOKEN or CLOUDFLARE_AUTH_TOKEN).
The current frame goes to Cloudflare with each question.
"""

from __future__ import annotations

import os
import re
from time import perf_counter

import httpx

from ..providers._http import client
from .gemini_decisions import QUESTION_NAME, _question, _rows
from .structured import answers, validate

DEFAULT_MODEL = "clef-flash"
SUPPORTED_MODELS = {"clef-flash", "clef", "clef-2", "clef-omni"}
BASE_URL = "https://api.cloudflare.com/client/v4"
ACCOUNT_ID = re.compile(r"[0-9a-f]{32}")
MAX_IMAGES = 4  # every Clef model takes at least four embedded images


class ClefDecider:
    def __init__(self, model=DEFAULT_MODEL, *, api_key=None, account_id=None, base_url=""):
        self.model = model
        self.api_key = api_key
        self.account_id = account_id
        self.base_url = (base_url or BASE_URL).rstrip("/")
        self.name = f"clef:{model}"

    async def decide(self, questions, *, text="", images=(), state=None):
        if not questions:
            return []
        validate(questions)
        if any(not QUESTION_NAME.fullmatch(q.name) for q in questions):
            raise ValueError("Clef question names must use 1 to 64 letters, digits, underscores or hyphens")
        account = self.account_id or os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
        if not self.api_key or not ACCOUNT_ID.fullmatch(account):
            raise RuntimeError("Clef needs CLOUDFLARE_ACCOUNT_ID (32 hex characters) and CLOUDFLARE_API_TOKEN")
        started = perf_counter()
        payload = {
            "model": self.model,
            "state": {"text": text, "context": state or {}},
            "questions": {q.name: _question(q) for q in questions},
        }
        if images:
            # The newest frames are the ones the question is about.
            payload["images"] = [{"content_type": f.mime, "base64": f.b64()} for f in images[-MAX_IMAGES:]]
        response = await client(self.base_url).post(
            f"{self.base_url}/accounts/{account}/ai/run/@cf/cloudflare/{self.model}",
            json=payload,
            headers={"Authorization": f"Bearer {self.api_key}"},
            timeout=httpx.Timeout(30.0, connect=10.0),
        )
        if response.status_code in (408, 429) or response.status_code >= 500:
            raise RuntimeError(f"Clef returned HTTP {response.status_code}")
        if response.status_code >= 400:
            raise ValueError(f"Clef returned HTTP {response.status_code}")
        try:
            reply = response.json()
            # The REST API wraps the model reply: {"result": {...}, "success": true}.
            if isinstance(reply, dict) and "result" in reply:
                reply = reply["result"]
            return answers(questions, _rows(questions, reply), self.name, started)
        except (ValueError, TypeError, RecursionError):
            raise ValueError("Clef returned no usable answers") from None


def create(model, config):
    model = model or DEFAULT_MODEL
    if model not in SUPPORTED_MODELS:
        raise ValueError(f"Clef supports {', '.join(sorted(SUPPORTED_MODELS))}")
    return ClefDecider(model, api_key=config.api_key("cloudflare"), base_url=config.base_url("cloudflare"))
