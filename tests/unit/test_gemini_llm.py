import json
from dataclasses import dataclass, field
from typing import Any

import pytest
from google.genai import errors as genai_errors
from google.genai import types

from pillole.core.config import Secrets, Settings
from pillole.core.retry import ProviderError
from pillole.core.steps import StepFailed
from pillole.providers.gemini import GeminiLlm


@dataclass
class FakeModels:
    responses: list[Any]
    calls: list[dict[str, Any]] = field(default_factory=list)

    def generate_content(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@dataclass
class FakeClient:
    models: FakeModels


def _ok(text: str) -> types.GenerateContentResponse:
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model",
                                                          parts=[types.Part(text=text)]))],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=1_000_000, candidates_token_count=100_000, thoughts_token_count=0
        ),
    )  # fmt: skip


def _llm(*responses: Any) -> tuple[GeminiLlm, FakeModels]:
    models = FakeModels(list(responses))
    return GeminiLlm(Settings.load(), Secrets(_env_file=None), client=FakeClient(models)), models


def _err(code: int) -> genai_errors.APIError:
    return genai_errors.APIError(code, {"error": {"message": "boom", "status": "S"}})


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pillole.core.retry.time.sleep", lambda _: None)


def test_json_request_wiring_and_cost() -> None:
    llm, models = _llm(_ok('{"segments": []}'))
    schema = {"type": "object", "properties": {"segments": {"type": "array"}}}
    out = llm.complete("trascrizione", system="istruzioni", json_schema=schema)
    assert json.loads(out.text) == {"segments": []}
    call = models.calls[0]
    assert call["model"] == "gemini-3.8-flash"
    assert call["contents"] == "trascrizione"
    cfg = call["config"]
    assert cfg.system_instruction == "istruzioni"
    assert cfg.response_mime_type == "application/json"
    assert cfg.response_json_schema == schema
    assert (out.input_tokens, out.output_tokens) == (1_000_000, 100_000)
    assert out.cost_usd == pytest.approx(0.30 + 0.25)


def test_plain_text_request_has_no_json_mode() -> None:
    llm, models = _llm(_ok("ciao"))
    assert llm.complete("p").text == "ciao"
    assert models.calls[0]["config"].response_mime_type is None


def test_transient_then_ok() -> None:
    llm, models = _llm(_err(503), _ok("ok"))
    assert llm.complete("p").text == "ok"
    assert len(models.calls) == 2


def test_permanent_and_exhausted() -> None:
    llm, _ = _llm(_err(400))
    with pytest.raises(ProviderError, match="rifiutata"):
        llm.complete("p")
    llm, models = _llm(*[_err(429)] * 4)
    with pytest.raises(StepFailed, match="4 tentativi"):
        llm.complete("p")
    assert len(models.calls) == 4


def test_cost_follows_prices_in_config_and_is_recorded_as_usage() -> None:
    from pillole.core.usage import collect

    models = FakeModels([_ok("{}")])
    prices = {"llm_input_per_mtoken": 1.0, "llm_output_per_mtoken": 10.0}
    settings = Settings.load(overrides={"prezzi": {"gemini": prices}})
    llm = GeminiLlm(settings, Secrets(_env_file=None), client=FakeClient(models))
    with collect() as used:
        out = llm.complete("p")
    assert out.cost_usd == pytest.approx(1.0 + 1.0)  # 1M in × $1 + 0.1M out × $10
    assert used == {"llm_calls": 1, "llm_input_tokens": 1_000_000, "llm_output_tokens": 100_000,
                    "cost_usd": pytest.approx(2.0)}  # fmt: skip
