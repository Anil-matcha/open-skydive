"""Offline contract tests for the Cloudflare Clef adapter."""

import asyncio
from types import SimpleNamespace

import pytest

from openskydive.cli import _key_vendor
from openskydive.config import Config
from openskydive.decide import clef, get_decider
from openskydive.decide.base import Question

ACCOUNT = "0123456789abcdef0123456789abcdef"


class FakeResponse:
    def __init__(self, body, status=200):
        self.body, self.status_code = body, status

    def json(self):
        return self.body


class FakeClient:
    def __init__(self, response):
        self.response, self.calls = response, []

    async def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.response


def questions():
    return [
        Question("addressed", "predicate", "Addressed to assistant?"),
        Question("target", "choice", "Which target?", ["Save", "Cancel"]),
        Question("risk", "score", "Risk level?", levels=3),
    ]


ANSWERS = {
    "addressed": {"type": "noul", "noul": 0.8},
    "target": {
        "type": "choice",
        "choice": "Save",
        "probabilities": {"Save": 0.9, "Cancel": 0.1},
        "confidence": 0.9,
    },
    "risk": {
        "type": "score",
        "score": 1.4,
        "legend": {"0": "a", "1": "b", "2": "c"},
        "probabilities": {"0": 0.1, "1": 0.4, "2": 0.5},
        "confidence": 0.6,
    },
}


def decider(**kwargs):
    return clef.ClefDecider(api_key="secret", account_id=ACCOUNT, **kwargs)


def test_clef_builds_the_workers_ai_request_and_maps_answers(monkeypatch):
    envelope = {"result": {"model": "clef-flash", "answers": ANSWERS, "usage": {}}, "success": True}
    client = FakeClient(FakeResponse(envelope))
    monkeypatch.setattr(clef, "client", lambda _url: client)
    frames = [SimpleNamespace(b64=lambda i=i: f"frame{i}", mime="image/jpeg") for i in range(5)]
    result = asyncio.run(
        decider(base_url="https://unit.test/v4/").decide(
            questions(), text="click Send", images=frames, state={"app": "Mail"}
        )
    )

    url, request = client.calls[0]
    assert url == f"https://unit.test/v4/accounts/{ACCOUNT}/ai/run/@cf/cloudflare/clef-flash"
    assert request["headers"] == {"Authorization": "Bearer secret"}
    body = request["json"]
    assert body["model"] == "clef-flash"
    assert body["state"] == {"text": "click Send", "context": {"app": "Mail"}}
    assert body["questions"]["addressed"] == {"type": "noul", "instructions": "Addressed to assistant?"}
    assert body["questions"]["target"]["criteria"] == {"Save": "", "Cancel": ""}
    assert len(body["questions"]["risk"]["criteria"]) == 3
    # Clef takes four images: the newest four are sent.
    assert body["images"] == [{"content_type": "image/jpeg", "base64": f"frame{i}"} for i in range(1, 5)]
    assert result[0].probability == 0.8 and result[1].choice == "Save" and result[2].score == 1.4
    assert result[2].probabilities == {"0": 0.1, "1": 0.4, "2": 0.5} and result[2].backend == "clef:clef-flash"


def test_clef_reads_an_unwrapped_reply_and_sends_no_images_field_without_frames(monkeypatch):
    client = FakeClient(FakeResponse({"answers": {"addressed": {"type": "noul", "noul": 0.1}}}))
    monkeypatch.setattr(clef, "client", lambda _url: client)
    result = asyncio.run(decider().decide([questions()[0]], text="hello"))
    assert result[0].probability == 0.1
    assert "images" not in client.calls[0][1]["json"]
    assert client.calls[0][0].startswith("https://api.cloudflare.com/client/v4/accounts/")


def test_clef_needs_a_token_and_a_well_formed_account_id(monkeypatch):
    monkeypatch.delenv("CLOUDFLARE_ACCOUNT_ID", raising=False)
    one = [questions()[0]]
    assert asyncio.run(clef.ClefDecider().decide([])) == []
    for bad in (
        clef.ClefDecider(account_id=ACCOUNT),  # no token
        clef.ClefDecider(api_key="secret"),  # no account
        clef.ClefDecider(api_key="secret", account_id="../../zones"),  # not an account id
    ):
        with pytest.raises(RuntimeError, match="CLOUDFLARE_ACCOUNT_ID") as error:
            asyncio.run(bad.decide(one))
        assert "secret" not in str(error.value)
    with pytest.raises(ValueError, match="question names"):
        asyncio.run(decider().decide([Question("bad name", "predicate", "x")]))


def test_clef_http_errors_and_bad_replies_raise_without_the_token(monkeypatch):
    client = FakeClient(FakeResponse({}, status=429))
    monkeypatch.setattr(clef, "client", lambda _url: client)
    one = [questions()[0]]
    with pytest.raises(RuntimeError, match="HTTP 429"):
        asyncio.run(decider().decide(one))
    client.response = FakeResponse({"success": False, "errors": [{"message": "secret"}]}, status=401)
    with pytest.raises(ValueError, match="HTTP 401") as error:
        asyncio.run(decider().decide(one))
    assert "secret" not in str(error.value)
    for body in (
        {"result": None, "success": False},
        {"result": {"answers": {}}},
        {"result": {"answers": {"addressed": {"type": "score", "score": 1}}}},
        {"result": {"answers": {"addressed": {"type": "noul", "noul": 7}}}},
    ):
        client.response = FakeResponse(body)
        with pytest.raises(ValueError, match="no usable answers"):
            asyncio.run(decider().decide(one))


def test_clef_spec_registry_key_env_and_base_url(monkeypatch):
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    monkeypatch.setenv("CLOUDFLARE_AUTH_TOKEN", "from-env")
    cfg = Config()
    built = get_decider("clef", cfg)
    assert built.name == "clef:clef-flash" and built.api_key == "from-env"
    assert built.base_url == "https://api.cloudflare.com/client/v4"
    assert get_decider("clef:clef-2", cfg).model == "clef-2"
    with pytest.raises(ValueError, match="supports"):
        get_decider("clef:other", cfg)
    assert _key_vendor("clef:clef-flash") == "cloudflare"
