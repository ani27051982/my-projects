"""BriefingWriter: asks the chat backend for a short briefing written from the fact sheet alone."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

from crewops.briefing.facts import FactSheet
from crewops.briefing.template import AUDIENCES, render
from crewops.common.resilience import CircuitBreaker, breakers_of
from crewops.notam import prompts
from crewops.notam.llm import ChatBackend


class BriefingWriter:
    def __init__(self, backend: ChatBackend, prompt_version: str = "briefing-v1") -> None:
        prompts.briefing_messages({}, "crew", prompt_version)  # fail fast on an unknown version
        self.backend = backend
        self.prompt_version = prompt_version

    @property
    def breakers(self) -> list[CircuitBreaker]:
        """The backend's circuit breaker (remote LLM servers only)."""
        return breakers_of(self.backend)

    def draft(self, facts: FactSheet, audience: str = "dispatcher") -> str:
        """The model's draft; it still has to pass the grounding check. Raises LlmError on no answer, and
        LlmUnavailable (a kind of LlmError) at once while the LLM circuit is open."""
        if audience not in AUDIENCES:
            raise ValueError(f"audience must be one of {AUDIENCES}")
        messages = prompts.briefing_messages(facts.model_dump(mode="json"), audience, self.prompt_version)
        return self.backend.complete(messages).strip()

    def template(self, facts: FactSheet, audience: str = "dispatcher") -> str:
        return render(facts, audience)
