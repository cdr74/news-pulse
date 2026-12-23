"""Hermetic offline unit tests for AgyCliProvider, MockProvider, GeminiProvider, OpenAICompat."""

from __future__ import annotations

import asyncio
import json
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from pulse.core.config import PulseSettings
from pulse.core.models import PriorBriefingItem, StoryCluster
from pulse.core.profiles import load_profile
from pulse.providers import (
    AgyCliProvider,
    GeminiProvider,
    LLMProviderError,
    MockProvider,
    OpenAICompatProvider,
    ShortlistCandidate,
    create_provider,
)

NOW = datetime(2026, 12, 23, 12, 0, 0, tzinfo=UTC)


def _sample_cluster(
    *,
    url: str = "https://openai.com/news/codex-cli-2",
    title: str = "OpenAI Launches Codex CLI 2.0",
    excerpt: str = "Sandboxed terminal coding agent with MCP support.",
    is_official: bool = True,
) -> StoryCluster:
    return StoryCluster(
        profile_id="ai-sdlc",
        iso_week="2026-W52",
        canonical_url=url,
        canonical_title=title,
        primary_source_id="openai-news",
        primary_source_name="OpenAI News",
        is_official_vendor=is_official,
        published_at=NOW,
        member_item_ids=["item-1"],
        outlet_count=2,
        community_points=220,
        combined_excerpt=excerpt,
    )


def _valid_eval_json(category: str = "coding agents & ides") -> str:
    return json.dumps(
        {
            "headline": "OpenAI Ships Codex CLI 2.0 With Sandboxed Subagents",
            "summary": "OpenAI released Codex CLI 2.0 featuring local sandboxing and MCP tooling.",
            "why_it_matters": "Improves safety and repeatability of terminal coding agents in CI.",
            "category": category,
            "event_status": "new_event",
            "related_prior_week": None,
            "concreteness_score": 0.94,
            "impact_score": 0.88,
            "novelty_score": 0.85,
            "is_fluff": False,
        }
    )


async def test_agy_cli_provider_enforces_sandbox_flags_stdin_and_envelope_unwrapping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = load_profile("ai-sdlc", Path("profiles"))
    cluster = _sample_cluster()
    prior = [
        PriorBriefingItem(
            iso_week="2026-W51",
            story_id="prior-1",
            headline="JetBrains Ships Junie GA",
            summary="Junie launched for IntelliJ IDEA.",
            url="https://blog.jetbrains.com/junie-ga",
            primary_source="JetBrains Blog",
        )
    ]

    captured: dict[str, Any] = {}

    class FakeProcess:
        def __init__(self, stdout: bytes, stderr: bytes = b"", returncode: int = 0) -> None:
            self._stdout = stdout
            self._stderr = stderr
            self.returncode = returncode
            self.killed = False

        async def communicate(self, input_bytes: bytes | None = None) -> tuple[bytes, bytes]:
            del input_bytes
            return self._stdout, self._stderr

        def kill(self) -> None:
            self.killed = True

    envelope = json.dumps({"structured_output": json.loads(_valid_eval_json())}).encode("utf-8")

    async def fake_exec(*cmd: str, **kwargs: Any) -> FakeProcess:
        captured["cmd"] = list(cmd)
        captured["cwd"] = kwargs.get("cwd")
        return FakeProcess(stdout=envelope)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

    provider = AgyCliProvider(
        binary_path="/usr/local/bin/agy",
        model_name="gemini-4-hydrogen-low",
        timeout_seconds=45.0,
    )
    result = await provider.evaluate_story(cluster, profile, prior_memory=prior)

    assert captured["cwd"] == tempfile.gettempdir()
    cmd: list[str] = captured["cmd"]
    assert cmd[0] == "/usr/local/bin/agy"
    assert "--disable-slash-commands" in cmd
    assert "--output-format" in cmd and "json" in cmd
    assert "--json-schema" in cmd
    assert "--model" in cmd and "gemini-4-hydrogen-low" in cmd

    print_args = [arg for arg in cmd if arg.startswith("--print=")]
    assert len(print_args) == 1
    prompt_text = print_args[0].removeprefix("--print=")
    assert "<PRIOR_BRIEFINGS_LAST_4_WEEKS>" in prompt_text
    assert "JetBrains Ships Junie GA" in prompt_text
    assert "<UNTRUSTED_STORY_DATA>" in prompt_text

    # Category case-normalized to profile taxonomy
    assert result.category == "Coding Agents & IDEs"
    assert result.concreteness_score == 0.94


async def test_agy_cli_provider_handles_missing_binary_nonzero_and_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = load_profile("ai-sdlc", Path("profiles"))
    cluster = _sample_cluster()
    provider = AgyCliProvider(binary_path="missing-agy", timeout_seconds=5.0)

    async def raise_not_found(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise FileNotFoundError("not found")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", raise_not_found)
    with pytest.raises(LLMProviderError, match="was not found"):
        await provider.evaluate_story(cluster, profile)

    class FailingProcess:
        returncode = 2

        async def communicate(self, input_bytes: bytes | None = None) -> tuple[bytes, bytes]:
            del input_bytes
            return b"", b"auth expired"

        def kill(self) -> None:
            pass

    async def return_failing(*args: Any, **kwargs: Any) -> FailingProcess:
        del args, kwargs
        return FailingProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", return_failing)
    with pytest.raises(LLMProviderError, match="exited with code 2"):
        await provider.evaluate_story(cluster, profile)

    class HangingProcess:
        returncode = None
        killed = False

        async def communicate(self, input_bytes: bytes | None = None) -> tuple[bytes, bytes]:
            del input_bytes
            if self.killed:
                return b"", b""
            await asyncio.sleep(5)
            return b"", b""

        def kill(self) -> None:
            self.killed = True

    hanging = HangingProcess()

    async def return_hanging(*args: Any, **kwargs: Any) -> HangingProcess:
        del args, kwargs
        return hanging

    async def immediate_timeout(coro: Any, timeout: float) -> Any:
        del timeout
        coro.close()
        raise TimeoutError()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", return_hanging)
    monkeypatch.setattr(asyncio, "wait_for", immediate_timeout)
    with pytest.raises(LLMProviderError, match="timed out"):
        await provider.evaluate_story(cluster, profile)
    assert hanging.killed is True


async def test_mock_provider_is_deterministic_non_degenerate_and_detects_rehashes() -> None:
    profile = load_profile("ai-sdlc", Path("profiles"))
    provider = MockProvider()

    cluster_a = _sample_cluster(
        url="https://openai.com/news/codex-cli-2",
        title="OpenAI Launches Codex CLI 2.0",
    )
    cluster_b = _sample_cluster(
        url="https://blog.cloudflare.com/agent-sandboxes",
        title="Cloudflare Ships Isolated Security Sandboxes",
        excerpt="Zero-trust micro-VM governance for running AI agents.",
    )

    out_a1 = await provider.evaluate_story(cluster_a, profile)
    out_a2 = await provider.evaluate_story(cluster_a, profile)
    out_b = await provider.evaluate_story(cluster_b, profile)

    assert out_a1 == out_a2
    assert out_a1.concreteness_score != out_b.concreteness_score
    assert out_a1.category in profile.categories
    assert out_b.category in profile.categories

    prior = [
        PriorBriefingItem(
            iso_week="2026-W51",
            story_id="prior-junie",
            headline="JetBrains Launches Junie Autonomous Coding Agent",
            summary="Junie shipped for IntelliJ.",
            url="https://blog.jetbrains.com/junie-launch",
            primary_source="JetBrains Blog",
        )
    ]
    rehash_cluster = _sample_cluster(
        url="https://blog.example.com/my-take-junie",
        title="JetBrains Launches Junie Autonomous Coding Agent Commentary",
        is_official=False,
    )
    rehash_eval = await provider.evaluate_story(rehash_cluster, profile, prior_memory=prior)
    assert rehash_eval.event_status == "rehash_or_commentary"
    assert rehash_eval.related_prior_week == "2026-W51"

    update_cluster = _sample_cluster(
        url="https://blog.jetbrains.com/junie-security-ga",
        title="JetBrains Launches Junie Autonomous Coding Agent Security GA",
        is_official=True,
    )
    update_eval = await provider.evaluate_story(update_cluster, profile, prior_memory=prior)
    assert update_eval.event_status == "material_update"


async def test_gemini_and_openai_compat_providers_via_mock_transport() -> None:
    profile = load_profile("ai-sdlc", Path("profiles"))
    cluster = _sample_cluster()
    shortlist = [
        ShortlistCandidate(
            story_id="s1",
            headline="Story One",
            summary="Summary one",
            primary_source="Vendor",
            is_official_vendor=True,
            url="https://example.com/1",
            category="Models & APIs",
            composite_score=0.9,
        ),
        ShortlistCandidate(
            story_id="s2",
            headline="Story Two",
            summary="Summary two",
            primary_source="Blog",
            is_official_vendor=False,
            url="https://example.com/2",
            category="Models & APIs",
            composite_score=0.8,
        ),
    ]
    curation_json = json.dumps(
        {
            "merges": [{"keep_story_id": "s1", "merge_story_ids": ["s2"], "reason": "Same launch"}],
            "drops": [],
        }
    )

    def gemini_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("x-goog-api-key") == "test-gemini-key"
        body = json.loads(request.content.decode("utf-8"))
        prompt_text = body["contents"][0]["parts"][0]["text"]
        text = curation_json if "Editor-in-Chief" in prompt_text else _valid_eval_json()
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": text}]}}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(gemini_handler)) as client:
        gem = GeminiProvider(api_key="test-gemini-key", client=client)
        eval_out = await gem.evaluate_story(cluster, profile)
        assert eval_out.category == "Coding Agents & IDEs"
        cur_out = await gem.curate_shortlist(shortlist, profile)
        assert len(cur_out.merges) == 1
        assert cur_out.merges[0].keep_story_id == "s1"

    def openai_handler(request: httpx.Request) -> httpx.Response:
        if "localhost:11434" not in str(request.url):
            assert request.headers.get("Authorization") == "Bearer test-openai-key"
        body = json.loads(request.content.decode("utf-8"))
        prompt_text = body["messages"][1]["content"]
        text = curation_json if "Editor-in-Chief" in prompt_text else _valid_eval_json()
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": text}}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(openai_handler)) as client:
        oai = OpenAICompatProvider(api_key="test-openai-key", client=client)
        oai_out = await oai.evaluate_story(cluster, profile)
        assert oai_out.headline.startswith("OpenAI Ships")

        ollama = OpenAICompatProvider(provider_name="ollama", client=client)
        oll_cur = await ollama.curate_shortlist(shortlist, profile)
        assert len(oll_cur.merges) == 1


def test_create_provider_factory_resolves_modes_and_validates_credentials(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    settings = PulseSettings()
    assert create_provider(settings, provider_override="agy").provider_name == "agy"
    assert create_provider(settings, provider_override="mock").provider_name == "mock"
    assert create_provider(settings, provider_override="ollama").provider_name == "ollama"

    with pytest.raises(LLMProviderError, match="GEMINI_API_KEY"):
        create_provider(settings, provider_override="gemini")
    with pytest.raises(LLMProviderError, match="OPENAI_API_KEY"):
        create_provider(settings, provider_override="openai_compat")
