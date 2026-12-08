"""Model discovery and resilient Gemini generation shared by all scripts."""

import os
import re
import time


MODEL_ALIAS = ""
FALLBACK_LITE_MODEL = "gemini-3.5-flash-lite"
BACKOFF_SECONDS = (15, 30, 45)
MAX_BACKOFF_SECONDS = 180
_VERSION = re.compile(r"gemini-(\d+(?:\.\d+)*)-flash")
_HTTP_CODE = re.compile(r"^\s*(\d{3})\b")
_EXCLUDED_MODEL_PARTS = (
    "preview",
    "experimental",
    "image",
    "audio",
    "tts",
    "speech",
    "embedding",
    "live",
    "latest",
)


class NoAvailableGeminiModel(RuntimeError):
    """No stable Flash model supporting generateContent was discovered."""


class GeminiResponseValidationError(ValueError):
    """HTTP 200 Gemini response rejected by structured validation without exposing body text."""

    def __init__(self, motivo, finish_reason="none", message="Resposta Gemini inválida"):
        super().__init__(message)
        self.motivo = motivo
        self.finish_reason = finish_reason


def _value(model, key):
    if isinstance(model, dict):
        return model.get(key)
    return getattr(model, key, None)


def _model_name(model):
    name = _value(model, "name")
    if not isinstance(name, str):
        return ""
    return name.removeprefix("models/")


def _version_key(name):
    match = _VERSION.search(name.lower())
    return tuple(int(part) for part in match.group(1).split(".")) if match else ()


def _finish_reason(response):
    candidates = _value(response, "candidates") or []
    first = candidates[0] if candidates else None
    raw = _value(first, "finish_reason") if first is not None else None
    if raw is None:
        return "none"
    name = getattr(raw, "name", None)
    val = name if isinstance(name, str) else getattr(raw, "value", raw)
    return str(val).rsplit(".", 1)[-1]


def _catalog_model_buckets(client):
    """
    Descobre modelos Flash estaveis com suporte a generateContent, separando:
    - primaria: modelos 'flash' padrao (maior capacidade de extracao);
    - fallback: modelos 'flash-lite' estaveis (pool de cota/capacidade distinto).
    """
    try:
        models = client.models.list()
        flash_candidates = []
        lite_candidates = []
        for model in models:
            name = _model_name(model)
            lower_name = name.lower()
            actions = _value(model, "supported_actions") or []
            if (
                "gemini" not in lower_name
                or "flash" not in lower_name
                or any(part in lower_name for part in _EXCLUDED_MODEL_PARTS)
                or re.search(r"(?:^|[-_.])exp(?:[-_.]|$)", lower_name)
                or "generatecontent" not in {str(action).lower() for action in actions}
                or not _version_key(name)
            ):
                continue
            if "lite" in lower_name:
                lite_candidates.append(name)
            else:
                flash_candidates.append(name)
    except Exception:
        raise RuntimeError("Não foi possível consultar a lista de modelos Gemini.") from None

    sort_key = lambda name: (_version_key(name), name)
    flash_sorted = sorted(set(flash_candidates), key=sort_key, reverse=True)
    lite_sorted = sorted(set(lite_candidates), key=sort_key, reverse=True)
    return flash_sorted, lite_sorted


def _catalog_model_names(client):
    flash_models, lite_models = _catalog_model_buckets(client)
    return flash_models + lite_models


def _rotate_after_preferred(models, preferred_model):
    if not preferred_model:
        return models
    normalized_pref = str(preferred_model).removeprefix("models/")
    if normalized_pref in models:
        idx = models.index(normalized_pref)
        return models[idx + 1 :] + models[:idx]
    return models


def _model_candidates(client, preferred_model, state):
    """
    Ordem de prioridade dos candidatos:
    1. GEMINI_MODEL (se configurado e nao marcado como indisponivel).
    2. preferred_model (modelo funcional ja comprovado em lote anterior, se nao indisponivel).
    3. Modelos Flash padrao estaveis do catalogo (pulando indisponiveis).
    4. Modelos Flash-Lite estaveis do catalogo (pool de cota distinto, pulando indisponiveis).
    5. Ultimo recurso: modelos com erro transitorio/validacao (cota/sobrecarga/resposta_invalida,
       nunca 404 ou timeout 504), tentados antes de virar 'persistente'.
    6. Sonda rotativa: se todos os modelos transitorios viraram 'persistente',
       alterna 1 sonda distinta por lote entre os pools (priorizando lite/flash alternados).
    """
    seen = set()
    unavailable = state.get("modelos_indisponiveis") or {}
    deferred = []
    persistent = []
    yielded_active = 0

    def emit(name, *, allow_defer=True):
        if not name:
            return ""
        normalized = str(name).removeprefix("models/")
        if normalized in seen:
            return ""
        seen.add(normalized)
        reason = unavailable.get(normalized)
        if reason in ("inexistente", "tempo"):
            return ""
        if reason == "persistente":
            if allow_defer:
                persistent.append(normalized)
            return ""
        if reason:
            if allow_defer:
                deferred.append(normalized)
            return ""
        return normalized

    configured = emit(os.getenv("GEMINI_MODEL", "").strip())
    if configured:
        yielded_active += 1
        yield configured, False, True

    preferred = emit(preferred_model) if preferred_model else ""
    if preferred:
        yielded_active += 1
        yield preferred, False, True

    if MODEL_ALIAS:
        alias = emit(MODEL_ALIAS, allow_defer=False)
        if alias:
            yielded_active += 1
            yield alias, False, True

    if "catalog_flash_models" not in state or "catalog_lite_models" not in state:
        flash_models, lite_models = _catalog_model_buckets(client)
        state["catalog_flash_models"] = flash_models
        state["catalog_lite_models"] = lite_models
        state["catalog_models"] = flash_models + lite_models
    flash_models = state["catalog_flash_models"]
    lite_models = state["catalog_lite_models"]
    if not flash_models and not lite_models:
        raise NoAvailableGeminiModel(
            "Nenhum modelo Flash estável disponível com suporte a generateContent."
        )

    for model in _rotate_after_preferred(flash_models, preferred_model):
        candidate = emit(model)
        if candidate:
            yielded_active += 1
            yield candidate, False, True

    for model in _rotate_after_preferred(lite_models, preferred_model):
        candidate = emit(model)
        if candidate:
            yielded_active += 1
            yield candidate, False, True

    if deferred:
        for model in deferred:
            yield model, True, (yielded_active == 0)
    elif yielded_active == 0 and persistent:
        lite_persistent = [m for m in persistent if "lite" in m.lower()]
        flash_persistent = [m for m in persistent if "lite" not in m.lower()]
        pool = []
        idx = 0
        while idx < len(lite_persistent) or idx < len(flash_persistent):
            if idx < len(lite_persistent):
                pool.append(lite_persistent[idx])
            if idx < len(flash_persistent):
                pool.append(flash_persistent[idx])
            idx += 1
        cursor = state.get("persistent_cursor", 0)
        chosen = pool[cursor % len(pool)]
        state["persistent_cursor"] = cursor + 1
        yield chosen, True, False


def _http_code(error):
    code = getattr(error, "code", None) or getattr(error, "status_code", None)
    if isinstance(code, int):
        return code
    if isinstance(code, str) and code.isdigit():
        return int(code)
    match = _HTTP_CODE.match(str(error))
    return int(match.group(1)) if match else None


def _is_missing_model(error):
    text = str(error).upper()
    status = str(getattr(error, "status", "") or "").upper()
    return (
        _http_code(error) == 404
        or status in ("NOT_FOUND", "MODEL_NOT_FOUND")
        or "NOT_FOUND" in text
        or "MODEL_NOT_FOUND" in text
    )


def _default_error_type(error):
    if _is_missing_model(error):
        return "inexistente"
    code = _http_code(error)
    text = str(error).upper()
    if (
        code == 504
        or isinstance(error, TimeoutError)
        or "TIMEOUT" in type(error).__name__.upper()
        or "DEADLINE_EXCEEDED" in text
        or "TIMED OUT" in text
    ):
        return "tempo"
    if code == 429 or "RESOURCE_EXHAUSTED" in text:
        return "cota"
    if code in (500, 502, 503) or "UNAVAILABLE" in text or "OVERLOADED" in text:
        return "sobrecarga"
    return "outro"


def _effective_model(response, requested):
    actual = getattr(response, "model_version", None)
    return actual.removeprefix("models/") if isinstance(actual, str) and actual else requested


def generate_with_fallback(
    client,
    prompt,
    config,
    parse_response,
    *,
    state=None,
    preferred_model=None,
    deadline=None,
    max_call_seconds=None,
    min_call_seconds=0,
    max_backoff_seconds=MAX_BACKOFF_SECONDS,
    max_call_backoff_seconds=None,
    call_with_timeout=None,
    classify_error=None,
):
    """Generate and parse content, falling through stable Flash and Flash-Lite candidates."""
    state = state if state is not None else {}
    state.setdefault("espera", 0)
    state.setdefault("modelos_indisponiveis", {})
    classify_error = classify_error or _default_error_type
    attempts = []
    call_wait = 0

    for model, is_last_resort, allow_backoff in _model_candidates(client, preferred_model, state):
        generic_retries = 0 if is_last_resort else 1
        model_backoff_index = 0
        attempt = 0
        while True:
            remaining = float("inf") if deadline is None else deadline - time.monotonic()
            call_seconds = remaining if max_call_seconds is None else min(max_call_seconds, remaining)
            if call_seconds < min_call_seconds:
                state["esgotado"] = True
                return None, "", attempts

            attempt += 1
            started = time.monotonic()
            try:
                invoke = lambda: client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=config,
                )
                response = call_with_timeout(invoke, call_seconds) if call_with_timeout else invoke()
                parsed = parse_response(response)
                effective_model = _effective_model(response, model)
                state["modelos_indisponiveis"].pop(model, None)
                state["modelos_indisponiveis"].pop(effective_model, None)
                attempts.append(
                    {
                        "modelo": effective_model,
                        "tentativa": attempt,
                        "status": "sucesso",
                        "duracao_s": round(time.monotonic() - started),
                    }
                )
                return parsed, effective_model, attempts
            except Exception as error:
                missing = _is_missing_model(error)
                kind = "inexistente" if missing else classify_error(error)
                record = {
                    "tentativa": attempt,
                    "status": "erro",
                    "tipo_erro": kind,
                    "duracao_s": round(time.monotonic() - started),
                }
                if isinstance(error, GeminiResponseValidationError):
                    record["http_code"] = 200
                    record["motivo_rejeicao"] = error.motivo
                    if error.finish_reason and error.finish_reason not in ("none", "STOP"):
                        record["finish_reason"] = error.finish_reason
                else:
                    code = 404 if missing and _http_code(error) is None else _http_code(error)
                    if code is not None:
                        record["http_code"] = code
                attempts.append(record)

                if missing:
                    state["modelos_indisponiveis"][model] = "inexistente"
                    break
                if kind == "tempo":
                    state["modelos_indisponiveis"][model] = "tempo"
                    break

                wait = 0
                retry_delay = 0
                if allow_backoff and kind in ("cota", "sobrecarga"):
                    if model_backoff_index < len(BACKOFF_SECONDS):
                        retry_delay = BACKOFF_SECONDS[model_backoff_index]
                        within_global = state["espera"] + retry_delay <= max_backoff_seconds
                        within_call = (
                            max_call_backoff_seconds is None
                            or call_wait + retry_delay <= max_call_backoff_seconds
                        )
                        if within_global and within_call:
                            wait = retry_delay
                elif kind == "outro" and generic_retries:
                    generic_retries -= 1
                    wait = 10

                remaining = float("inf") if deadline is None else deadline - time.monotonic()
                if wait + min_call_seconds > remaining:
                    wait = 0
                if not wait:
                    if kind in ("cota", "sobrecarga"):
                        state["modelos_indisponiveis"][model] = (
                            "persistente" if is_last_resort else kind
                        )
                    elif kind == "outro":
                        state["modelos_indisponiveis"][model] = (
                            "persistente" if is_last_resort else "resposta_invalida"
                        )
                    break
                if retry_delay:
                    model_backoff_index += 1
                    state["espera"] += retry_delay
                    call_wait += retry_delay

                record["espera_antes_da_proxima_s"] = wait
                time.sleep(wait)

    return None, "", attempts
