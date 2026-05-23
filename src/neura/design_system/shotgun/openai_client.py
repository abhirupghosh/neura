"""Thin async wrapper over the OpenAI Images API.

We don't pull in the official ``openai`` SDK here even though it ships
with Neura — going through httpx keeps the dependency surface obvious
(the engine just needs ``POST /v1/images/generations``) and avoids a
SDK-version coupling. The SDK is fine for richer call paths; raw
images don't need it.

The model name is parameterised but the engine pins it to the
constant :data:`DEFAULT_SHOTGUN_MODEL`. Callers MUST NOT substitute
``gpt-image-1`` etc. for the shotgun path — every persisted run
records the literal model name and downstream replay code keys on it.
"""

from __future__ import annotations

import base64
import logging

import httpx

from neura.observability.langfuse import (
    end_langfuse_observation,
    get_langfuse_client,
    start_langfuse_observation,
    update_langfuse_observation,
)

logger = logging.getLogger(__name__)


class ShotgunGenerationError(RuntimeError):
    """Raised when the OpenAI Images API fails for any reason.

    The engine catches this, marks the run ``failed``, and records the
    message on ``prototype_runs.error`` for the UI to surface.
    """


_OPENAI_IMAGES_ENDPOINT = "https://api.openai.com/v1/images/generations"
_REQUEST_TIMEOUT_SECONDS = 120.0


class OpenAIImageClient:
    """Async client for the Images API; one instance per process is fine.

    Constructed with an explicit API key so tests can plug in dummy
    credentials without touching ``settings.openai_api_key`` directly.
    """

    def __init__(self, *, api_key: str, timeout_seconds: float = _REQUEST_TIMEOUT_SECONDS) -> None:
        if not api_key:
            raise ShotgunGenerationError(
                "OPENAI_API_KEY is not configured; the shotgun cannot generate images."
            )
        self._api_key = api_key
        self._timeout = httpx.Timeout(timeout_seconds)

    async def generate_image(
        self,
        *,
        prompt: str,
        model: str,
        size: str,
        n: int = 1,
    ) -> list[bytes]:
        """Generate ``n`` images for ``prompt`` and return raw PNG bytes.

        The image API accepts ``n>1`` for some models, but we keep the
        ``n=1`` happy path because the engine fans out variants with
        different prompts. The signature still supports ``n>1`` for the
        rare case a caller wants exact duplicates.

        Args:
            prompt: The full prompt the model will render. ~3k chars max
                in practice; we don't enforce a length here because
                different models have different windows.
            model: The image model name; persisted verbatim into
                ``prototype_runs.model``. Always
                :data:`DEFAULT_SHOTGUN_MODEL` for the shotgun path.
            size: One of ``1024x1024``, ``1024x1536``, ``1536x1024``.
                Validated server-side; we don't gate on it here so
                that a model adding new sizes still works.
            n: Number of variants in this single call.

        Returns:
            One ``bytes`` blob per variant, decoded from the API's base64
            response. The list length always equals ``n`` on success.

        Raises:
            ShotgunGenerationError: any non-2xx response, malformed JSON,
                or missing image bytes.
        """
        payload: dict[str, object] = {
            "model": model,
            "prompt": prompt,
            "n": n,
            "size": size,
        }
        # ``gpt-image-*`` models always return ``b64_json`` and reject
        # ``response_format`` outright. Only forward the parameter for
        # legacy DALL·E models that still honour it.
        if not model.startswith("gpt-image"):
            payload["response_format"] = "b64_json"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        observation = start_langfuse_observation(
            get_langfuse_client(),
            name="neura.openai.image_generation",
            as_type="generation",
            input=payload,
            model=model,
            model_parameters={"size": size, "n": n},
            metadata={"source": "design_system_shotgun"},
        )
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(
                    _OPENAI_IMAGES_ENDPOINT,
                    headers=headers,
                    json=payload,
                )
        except httpx.HTTPError as exc:
            update_langfuse_observation(
                observation,
                output={"error": str(exc)},
                level="ERROR",
                status_message=f"{type(exc).__name__}: {exc}",
            )
            end_langfuse_observation(observation)
            raise ShotgunGenerationError(
                f"OpenAI Images API request failed: {type(exc).__name__}: {exc}"
            ) from exc

        if resp.status_code >= 400:
            # Try to surface the server-provided error body for debugging;
            # falls back to the bare status when the body isn't JSON.
            detail: str
            try:
                detail = resp.json().get("error", {}).get("message") or resp.text
            except ValueError:
                detail = resp.text
            update_langfuse_observation(
                observation,
                output={"status": resp.status_code, "body": resp.text[:2000]},
                level="ERROR",
                status_message=f"OpenAI Images API returned {resp.status_code}",
            )
            end_langfuse_observation(observation)
            raise ShotgunGenerationError(
                f"OpenAI Images API returned {resp.status_code}: {detail[:500]}"
            )

        try:
            body = resp.json()
        except ValueError as exc:
            update_langfuse_observation(
                observation,
                output={"status": resp.status_code, "body": resp.text[:2000]},
                level="ERROR",
                status_message="OpenAI Images API returned non-JSON body",
            )
            end_langfuse_observation(observation)
            raise ShotgunGenerationError(
                f"OpenAI Images API returned non-JSON body: {resp.text[:500]}"
            ) from exc

        data = body.get("data") or []
        if not isinstance(data, list) or len(data) == 0:
            update_langfuse_observation(
                observation,
                output={"body": body},
                level="ERROR",
                status_message="OpenAI Images API returned no images",
            )
            end_langfuse_observation(observation)
            raise ShotgunGenerationError(f"OpenAI Images API returned no images: {body!r}")

        images: list[bytes] = []
        for idx, item in enumerate(data):
            b64 = item.get("b64_json") if isinstance(item, dict) else None
            if not isinstance(b64, str) or not b64:
                update_langfuse_observation(
                    observation,
                    output={"variant_index": idx, "body": body},
                    level="ERROR",
                    status_message=f"Variant {idx} missing b64_json",
                )
                end_langfuse_observation(observation)
                raise ShotgunGenerationError(
                    f"OpenAI Images API variant {idx} is missing b64_json: {item!r}"
                )
            try:
                images.append(base64.b64decode(b64))
            except (ValueError, TypeError) as exc:
                update_langfuse_observation(
                    observation,
                    output={"variant_index": idx, "body": body},
                    level="ERROR",
                    status_message=f"Invalid base64 image: {exc}",
                )
                end_langfuse_observation(observation)
                raise ShotgunGenerationError(
                    f"OpenAI Images API variant {idx} has invalid base64: {exc}"
                ) from exc
        update_langfuse_observation(
            observation,
            output={
                "status": resp.status_code,
                "image_count": len(images),
                "response_keys": sorted(body.keys()),
            },
        )
        end_langfuse_observation(observation)
        return images
