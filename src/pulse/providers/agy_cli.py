"""Hardened local Antigravity CLI (``agy``) LLM provider."""

from __future__ import annotations

import asyncio
import json
import tempfile
from collections.abc import Sequence

from pydantic import BaseModel

from pulse.core.models import LLMProviderName, PriorBriefingItem, StoryCluster, TopicProfile
from pulse.providers.base import (
    EditorCurationOutput,
    EditorialLLMOutput,
    LLMProviderError,
    ShortlistCandidate,
    build_curation_prompt,
    build_editorial_prompt,
    normalize_category,
    parse_structured_json,
)


class AgyCliProvider:
    """Zero-cost local LLM provider executing ``agy -p`` in an isolated temp directory."""

    def __init__(
        self,
        *,
        binary_path: str = "agy",
        model_name: str | None = None,
        timeout_seconds: float = 90.0,
    ) -> None:
        self._binary_path = binary_path
        self._model_name = model_name or ""
        self._timeout_seconds = max(5.0, timeout_seconds)

    @property
    def provider_name(self) -> LLMProviderName:
        return "agy"

    @property
    def model_name(self) -> str:
        return self._model_name or "agy-default"

    def _build_command(self, schema_cls: type[BaseModel]) -> list[str]:
        schema_json = json.dumps(schema_cls.model_json_schema(), separators=(",", ":"))
        cmd = [
            self._binary_path,
            "-p",
            "--output-format",
            "json",
            "--json-schema",
            schema_json,
            "--disable-slash-commands",
            "--mode",
            "plan",
            "--print-timeout",
            f"{int(self._timeout_seconds)}s",
        ]
        if self._model_name:
            cmd.extend(["--model", self._model_name])
        return cmd

    async def _invoke[TModel: BaseModel](self, prompt: str, schema_cls: type[TModel]) -> TModel:
        cmd = self._build_command(schema_cls)
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=tempfile.gettempdir(),
            )
        except FileNotFoundError as exc:
            raise LLMProviderError(
                f"Antigravity CLI binary {self._binary_path!r} was not found on PATH. "
                "Install agy or configure AGY_BINARY_PATH / PULSE_LLM_PROVIDER."
            ) from exc
        except OSError as exc:
            raise LLMProviderError(f"Failed to launch agy CLI subprocess: {exc}") from exc

        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                proc.communicate(prompt.encode("utf-8")),
                timeout=self._timeout_seconds + 15.0,
            )
        except TimeoutError as exc:
            proc.kill()
            await proc.communicate()
            raise LLMProviderError(f"agy CLI timed out after {self._timeout_seconds:.0f}s") from exc

        stdout_text = stdout_bytes.decode("utf-8", errors="replace").strip()
        stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()

        if proc.returncode != 0:
            detail = stderr_text[:400] or stdout_text[:400] or "no diagnostic output"
            raise LLMProviderError(f"agy CLI exited with code {proc.returncode}: {detail}")

        return parse_structured_json(stdout_text, schema_cls)

    async def evaluate_story(
        self,
        cluster: StoryCluster,
        profile: TopicProfile,
        prior_memory: Sequence[PriorBriefingItem] = (),
    ) -> EditorialLLMOutput:
        prompt = build_editorial_prompt(cluster, profile, prior_memory)
        output = await self._invoke(prompt, EditorialLLMOutput)
        normalized_cat = normalize_category(output.category, profile.categories)
        if normalized_cat != output.category:
            return output.model_copy(update={"category": normalized_cat})
        return output

    async def curate_shortlist(
        self,
        candidates: Sequence[ShortlistCandidate],
        profile: TopicProfile,
        prior_memory: Sequence[PriorBriefingItem] = (),
    ) -> EditorCurationOutput:
        if len(candidates) <= 1 and not prior_memory:
            return EditorCurationOutput()
        prompt = build_curation_prompt(candidates, profile, prior_memory)
        return await self._invoke(prompt, EditorCurationOutput)
