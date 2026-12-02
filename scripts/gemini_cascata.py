"""Model discovery and resilient Gemini generation shared by all scripts."""

import os
import re
import time


MODEL_ALIAS = "gemini-flash-latest"
BACKOFF_SECONDS = (15, 30, 45)
MAX_BACKOFF_SECONDS = 180
_VERSION = re.compile(r"gemini-(\d+(?:\.\d+)*)-flash")
_HTTP_CODE = re.compile(r"^\s*(\d{3})\b")
_EXCLUDED_MODEL_PARTS = ("preview", "experimental", "exp", "lite", "image", "audio")


class NoAvailableGeminiModel(RuntimeError):
    """No stable Flash model supporting generateContent was discovered."""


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


def _catalog_model_names(client):
    try:
        models = client.models.list()
        candidates = []
        for model in models:
            name = _model_name(model)
            lower_name = name.lower()
            actions = _value(model, "supported_actions") or []
            if (
                "gemini" not in lower_name
                or "flash" not in lower_name
                or any(part in lower_name for part in _EXCLUDED_MODEL_PARTS)
                or "generatecontent" not in {str(action).lower() for action in actions}
                or not _version_key(name)
            ):
                continue
            candidates.append(name)
    except Exception:
        raise RuntimeError("Não foi possível consultar a lista de modelos Gemini.") from None

    return sorted(set(candidates), key=lambda name: (_version_key(name), name), reverse=True)


def _model_candidates(client, preferred_model, state):
    """
    Ordem de prioridade dos candidatos:
    1. GEMINI_MODEL (se configurado e nao marcado como indisponivel).
    2. preferred_model (modelo funcional ja comprovado em lote anterior, se nao indisponivel).
    3. MODEL_ALIAS (se nao indisponivel).
    4. Catalogo de modelos Flash estaveis (pulando indisponiveis).
    5. Ultimo recurso: modelos marcados como indisponiveis por erro transitorio
       (nao 404), tentados uma unica vez sem gasto de backoff caso todos os
       demais tenham falhado.
    """
    seen = set()
    unavailable = state.get("modelos_indisponiveis") or {}
    deferred = []

    def emit(name):
        if not name:
            return ""
        normalized = str(name).removeprefix("models/")
        if normalized in seen:
            return ""
        seen.add(normalized)
        reason = unavailable.get(normalized)
        if reason == "inexistente":
            return ""
        if reason:
            deferred.append(normalized)
            return ""
        return normalized

    configured = emit(os.getenv("GEMINI_MODEL", "").strip())
    if configured:
        yield configured, False

    preferred = emit(preferred_model) if preferred_model else ""
    if preferred:
        yield preferred, False

    alias = emit(MODEL_ALIAS)
    if alias:
        yield alias, False

    if "catalog_models" not in state:
        state["catalog_models"] = _catalog_model_names(client)
    catalog = state["catalog_models"]
    if not catalog:
        raise NoAvailableGeminiModel(
            "Nenhum modelo Flash estável disponível com suporte a generateContent."
        )

    if preferred_model:
        normalized_pref = str(preferred_model).removeprefix("models/")
        if normalized_pref in catalog:
            idx = catalog.index(normalized_pref)
            remaining_models = catalog[idx + 1 :] + catalog[:idx]
        else:
            remaining_models = catalog
    else:
        remaining_models = catalog

    for model in remaining_models:
        candidate = emit(model)
        if candidate:
            yield candidate, False

    # Ultimo recurso: se todos os modelos ativos falharam, tenta uma vez
    # os modelos que sofreram erro transitorio antes de desistir do lote.
    for model in deferred:
        yield model, True


def _http_code(error):
    code = getattr(error, "code", None)
    if isinstance(code, int):
        return code
    match = _HTTP_CODE.match(str(error))
    return int(match.group(1)) if match else None


def _is_missing_model(error):
    text = str(error).upper()
    return _http_code(error) == 404 or "NOT_FOUND" in text or "MODEL_NOT_FOUND" in text


def _default_error_type(error):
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
    call_with_timeout=None,
    classify_error=None,
):
    """Generate and parse content, falling through stable Flash model candidates."""
    state = state if state is not None else {}
    state.setdefault("espera", 0)
    state.setdefault("modelos_indisponiveis", {})
    classify_error = classify_error or _default_error_type
    attempts = []

    for model, is_last_resort in _model_candidates(client, preferred_model, state):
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
                kind = classify_error(error)
                record = {
                    "tentativa": attempt,
                    "status": "erro",
                    "tipo_erro": kind,
                    "duracao_s": round(time.monotonic() - started),
                }
                attempts.append(record)

                if _is_missing_model(error):
                    state["modelos_indisponiveis"][model] = "inexistente"
                    break
                if kind == "tempo":
                    state["modelos_indisponiveis"][model] = "tempo"
                    break

                wait = 0
                retry_delay = 0
                if not is_last_resort and kind in ("cota", "sobrecarga"):
                    if model_backoff_index < len(BACKOFF_SECONDS):
                        retry_delay = BACKOFF_SECONDS[model_backoff_index]
                        if state["espera"] + retry_delay <= max_backoff_seconds:
                            wait = retry_delay
                elif kind == "outro" and generic_retries:
                    generic_retries -= 1
                    wait = 10

                remaining = float("inf") if deadline is None else deadline - time.monotonic()
                if wait + min_call_seconds > remaining:
                    wait = 0
                if not wait:
                    if kind in ("cota", "sobrecarga"):
                        state["modelos_indisponiveis"][model] = kind
                    break
                if retry_delay:
                    model_backoff_index += 1
                    state["espera"] += retry_delay

                record["espera_antes_da_proxima_s"] = wait
                time.sleep(wait)

    return None, "", attempts
