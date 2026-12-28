"""Voice transport handlers (Athena D-1 extraction).

Moved verbatim from :mod:`athena.api.app` at the route-domain boundary: the
factory stays a route table; this module owns the ``/v1/voice*`` and
``/v1/tasks/{id}/voice`` handler builders plus their wire helpers.
"""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Mapping
from typing import Any

from athena.api.app import HTTPError, _status_for_error, json_response
from athena.api.serial import _get_status, _get_task_id, _iso, _maybe_result, _serializable  # noqa: F401
from athena.protocol.tasks import AgentRequest, AutonomyLevel


async def _read_voice_audio(
    request: Any, service: Any
) -> tuple[bytes, str, str, Mapping[str, Any]]:
    """Read bounded raw-audio or JSON/base64 voice input."""
    config = getattr(service, "config", None)
    voice_config = getattr(config, "voice", None)
    max_bytes = int(getattr(voice_config, "max_input_bytes", 25 * 1024 * 1024))
    content_type = str(request.headers.get("content-type", "audio/wav"))
    media_type = content_type.split(";", 1)[0].strip().lower()
    wire_limit = (
        (max_bytes * 4 + 2) // 3 + 16 * 1024 if media_type == "application/json" else max_bytes
    )
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            # JSON/base64 adds roughly one third over the decoded audio. The
            # post-decode check below remains authoritative.
            if int(content_length) > wire_limit:
                from athena.protocol.errors import VoiceInputError

                raise VoiceInputError("voice input exceeds the configured size limit")
        except ValueError:
            pass
    metadata: Mapping[str, Any] = {}
    if media_type == "application/json":
        raw_body = await _read_request_bytes(request, wire_limit)
        try:
            body = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            from athena.protocol.errors import VoiceInputError

            raise VoiceInputError("voice JSON body is invalid", cause=exc) from exc
        if not isinstance(body, Mapping):
            from athena.protocol.errors import VoiceInputError

            raise VoiceInputError("voice JSON body must be an object")
        encoded = body.get("audio_base64")
        if not isinstance(encoded, str) or not encoded:
            from athena.protocol.errors import VoiceInputError

            raise VoiceInputError("voice JSON requires a non-empty audio_base64 field")
        try:
            data = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            from athena.protocol.errors import VoiceInputError

            raise VoiceInputError("audio_base64 is not valid base64", cause=exc) from exc
        mime_type = str(body.get("mime_type") or "audio/wav")
        filename = str(body.get("filename") or "voice-input")
        metadata = body
    else:
        data = await _read_request_bytes(request, max_bytes)
        mime_type = media_type or "audio/wav"
        filename = str(request.headers.get("x-filename") or "voice-input")
    if len(data) > max_bytes:
        from athena.protocol.errors import VoiceInputError

        raise VoiceInputError("voice input exceeds the configured size limit")
    return data, mime_type, filename, metadata


async def _read_request_bytes(request: Any, limit: int) -> bytes:
    """Read a request body incrementally with a hard wire-size ceiling."""
    if limit <= 0:
        raise ValueError("request body limit must be positive")
    stream = getattr(request, "stream", None)
    if callable(stream):
        chunks: list[bytes] = []
        size = 0
        async for chunk in stream():
            data = bytes(chunk)
            size += len(data)
            if size > limit:
                from athena.protocol.errors import VoiceInputError

                raise VoiceInputError("voice input exceeds the configured size limit")
            chunks.append(data)
        return b"".join(chunks)
    body = await request.body()
    if len(body) > limit:
        from athena.protocol.errors import VoiceInputError

        raise VoiceInputError("voice input exceeds the configured size limit")
    return body


async def _voice_audio_response(service: Any, synthesis: Any) -> Any:
    from starlette.responses import Response

    artifacts = getattr(service, "_artifacts", None)
    if artifacts is None:
        from athena.protocol.errors import VoiceUnavailable

        raise VoiceUnavailable("artifact store is unavailable for voice output")
    data = await artifacts.load(synthesis.artifact)
    fmt = str(getattr(synthesis, "response_format", "mp3"))
    mime = getattr(synthesis.artifact, "mime_type", None) or "audio/mpeg"
    return Response(
        content=data,
        media_type=mime,
        headers={
            "X-Athena-Artifact-URI": str(synthesis.artifact.uri),
            "Content-Disposition": f'inline; filename="athena-voice.{fmt}"',
        },
    )


def _voice_health_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        del request
        health = service.voice_health()
        status = 200 if health.get("state") in {"ready", "disabled"} else 503
        return json_response({"voice": health}, status=status)

    return handler


def _voice_transcribe_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        try:
            data, mime_type, filename, metadata = await _read_voice_audio(request, service)
            transcript = await service.transcribe_voice(
                data,
                mime_type=mime_type,
                filename=filename,
                language=(str(metadata["language"]) if metadata.get("language") else None),
            )
            return json_response({"transcript": transcript.to_dict()})
        except HTTPError:
            raise
        except Exception as exc:  # noqa: BLE001 - transport error translation boundary
            raise _status_for_error(exc)

    return handler


def _voice_turn_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        try:
            data, mime_type, filename, metadata = await _read_voice_audio(request, service)
            transcript = await service.transcribe_voice(
                data,
                mime_type=mime_type,
                filename=filename,
                language=(str(metadata["language"]) if metadata.get("language") else None),
            )
            session_id = metadata.get("session_id")
            task_id = metadata.get("task_id")
            if session_id is not None and not isinstance(session_id, str):
                raise HTTPError(400, "validation_error", "session_id must be a string or null")
            if task_id is not None and not isinstance(task_id, str):
                raise HTTPError(400, "validation_error", "task_id must be a string or null")
            autonomy: AutonomyLevel | None = None
            if metadata.get("autonomy") is not None:
                try:
                    autonomy = AutonomyLevel(str(metadata["autonomy"]))
                except ValueError as exc:
                    raise HTTPError(400, "validation_error", "invalid autonomy") from exc
            voice_attachment: Any = {
                "kind": "voice",
                "ref": transcript.artifact.uri,
                "source_id": transcript.artifact.id,
                "summary": "immutable audio captured for this voice turn",
            }
            request_envelope = AgentRequest(
                prompt=transcript.text,
                session_id=session_id,
                task_id=task_id,
                autonomy=autonomy,
                # Keep the captured audio as provenance without making the
                # reasoning model consume it a second time after transcription.
                attachments=(voice_attachment,),
                metadata={
                    "voice_input_artifact": transcript.artifact.uri,
                    "voice_transcription_provider": transcript.provider,
                    "voice_transcription_model": transcript.model,
                },
            )
            task = await service.submit(request_envelope, wait=False)
            task_id_value = _get_task_id(task)
            return json_response(
                {
                    "task_id": task_id_value,
                    "session_id": getattr(task, "session_id", None) or session_id,
                    "status": "QUEUED",
                    "transcript": transcript.to_dict(),
                    "voice_result_endpoint": f"/v1/tasks/{task_id_value}/voice",
                },
                status=202,
            )
        except HTTPError:
            raise
        except Exception as exc:  # noqa: BLE001 - transport error translation boundary
            raise _status_for_error(exc)

    return handler


def _voice_synthesize_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        try:
            body = await request.json()
            if not isinstance(body, Mapping) or not isinstance(body.get("text"), str):
                raise HTTPError(400, "validation_error", "field 'text' is required")
            synthesis = await service.synthesize_voice(
                body["text"],
                voice=(str(body["voice"]) if body.get("voice") else None),
                response_format=(
                    str(body["response_format"]) if body.get("response_format") else None
                ),
            )
            return await _voice_audio_response(service, synthesis)
        except HTTPError:
            raise
        except Exception as exc:  # noqa: BLE001 - transport error translation boundary
            raise _status_for_error(exc)

    return handler


def _task_voice_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        try:
            body: Mapping[str, Any] = {}
            if request.headers.get("content-length", "0") != "0":
                try:
                    decoded = await request.json()
                    if isinstance(decoded, Mapping):
                        body = decoded
                except Exception:
                    body = {}
            synthesis = await service.synthesize_task_result(
                request.path_params["task_id"],
                voice=(str(body["voice"]) if body.get("voice") else None),
                response_format=(
                    str(body["response_format"]) if body.get("response_format") else None
                ),
            )
            return await _voice_audio_response(service, synthesis)
        except HTTPError:
            raise
        except Exception as exc:  # noqa: BLE001 - transport error translation boundary
            raise _status_for_error(exc)

    return handler
