"""Bounded voice surface for the service facade.

Extracted from :mod:`athena.service.service` at the voice-ownership boundary:
the service facade delegates to the voice runtime; this mixin owns the
caller-facing voice operations so the facade stays within its composition
budget. Voice credentials and transport remain owned by the voice runtime.
"""

from __future__ import annotations

from typing import Any


class ServiceVoiceMixin:
    """Voice operations delegated to the configured voice runtime."""

    def voice_health(self) -> dict[str, Any]:
        """Return bounded voice readiness without exposing credentials."""
        if self._voice is None:
            return {"enabled": False, "state": "not_started"}
        return self._voice.health()

    async def transcribe_voice(
        self,
        data: bytes,
        *,
        mime_type: str,
        filename: str = "voice-input",
        language: str | None = None,
        task_id: str | None = None,
    ):
        """Transcribe audio through the configured voice route."""
        if self._voice is None:
            from athena.protocol.errors import VoiceUnavailable

            raise VoiceUnavailable("voice subsystem is not started")
        return await self._voice.transcribe(
            data,
            mime_type=mime_type,
            filename=filename,
            language=language,
            task_id=task_id,
        )

    async def synthesize_voice(
        self,
        text: str,
        *,
        task_id: str | None = None,
        voice: str | None = None,
        response_format: str | None = None,
    ):
        """Synthesize bounded spoken output into a task-owned artifact."""
        if self._voice is None:
            from athena.protocol.errors import VoiceUnavailable

            raise VoiceUnavailable("voice subsystem is not started")
        return await self._voice.synthesize(
            text,
            task_id=task_id,
            voice=voice,
            response_format=response_format,
        )

    async def synthesize_task_result(
        self,
        task_id: str,
        *,
        voice: str | None = None,
        response_format: str | None = None,
    ):
        """Speak the durable task summary once the task has finalized."""
        from athena.protocol.errors import VoiceResultNotReady

        result = await self.get_result(task_id)
        if result is None:
            raise VoiceResultNotReady(f"result not ready for task {task_id!r}")
        summary = str(getattr(result, "summary", "") or "").strip()
        if not summary:
            raise VoiceResultNotReady(f"task {task_id!r} has no speakable summary")
        return await self.synthesize_voice(
            summary,
            task_id=task_id,
            voice=voice,
            response_format=response_format,
        )


__all__ = ["ServiceVoiceMixin"]
