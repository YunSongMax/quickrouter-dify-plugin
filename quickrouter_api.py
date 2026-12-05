import json
import re
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from time import sleep
from typing import TypeVar
from urllib.parse import urlsplit

import httpx


BASE_URL = "https://api.quickrouter.ai/v1"
HOST = "api.quickrouter.ai"
RETRY_STATUSES = {429, 502, 503, 504}
FALLBACK_STATUSES = RETRY_STATUSES | {500}
MAX_RETRY_WAIT = 10.0
Result = TypeVar("Result")


class QuickRouterError(Exception):
    def __init__(self, message: str, *, status_code: int | None = None, retry_after: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


class AuthenticationError(QuickRouterError):
    pass


class ConnectionError(QuickRouterError):
    pass


class RateLimitError(QuickRouterError):
    pass


class ServiceError(QuickRouterError):
    pass


class RequestError(QuickRouterError):
    pass


class IncompleteStreamError(ServiceError):
    pass


def base_url(raw: str | None) -> str:
    if raw is None or isinstance(raw, str) and not raw.strip():
        return BASE_URL
    if not isinstance(raw, str) or not raw.isascii():
        raise RequestError("Use the official HTTPS QuickRouter API Base URL.")
    value = raw.strip()
    try:
        parsed = urlsplit(value)
        allowed = (
            parsed.scheme == "https" and parsed.hostname == HOST
            and parsed.netloc.lower() in {HOST, f"{HOST}:443"}
            and parsed.path in {"", "/", "/v1", "/v1/"}
            and not any(character in value for character in "?#\\\t\r\n")
        )
    except ValueError:
        allowed = False
    if not allowed:
        raise RequestError("API Base URL must be https://api.quickrouter.ai/v1 (or its official origin).")
    return BASE_URL


def model_id(raw: str) -> str:
    value = raw.strip() if isinstance(raw, str) else ""
    if not 1 <= len(value) <= 256 or not value.isprintable() or any(char.isspace() for char in value):
        raise RequestError("Enter the exact QuickRouter model ID shown in the console.")
    return value


def client(credentials: dict) -> httpx.Client:
    endpoint = base_url(credentials.get("endpoint_url"))
    key = credentials.get("api_key")
    if not isinstance(key, str) or not key.strip() or not re.fullmatch(r"[!-~]+", key.strip()):
        raise AuthenticationError("Enter a valid QuickRouter API Key from the console.")
    return httpx.Client(
        base_url=endpoint,
        headers={"Authorization": "Bearer " + key.strip()},
        timeout=httpx.Timeout(105, connect=10),
        follow_redirects=False,
        trust_env=False,
    )


def check(response: httpx.Response) -> None:
    code = response.status_code
    if 200 <= code < 300:
        return
    if code == 401:
        raise AuthenticationError("QuickRouter returned 401. Verify that the API Key is active and belongs to QuickRouter.")
    if code == 403:
        raise AuthenticationError("QuickRouter returned 403. Check the API Key's permissions, model group and access policy.")
    if code == 429:
        raise RateLimitError(
            "QuickRouter returned 429. Check the account quota and request rate before retrying.",
            status_code=code, retry_after=response.headers.get("Retry-After"),
        )
    if 500 <= code < 600:
        raise ServiceError(
            "QuickRouter returned a server error. Check service status before retrying.",
            status_code=code, retry_after=response.headers.get("Retry-After"),
        )
    if 300 <= code < 400:
        raise ServiceError("QuickRouter returned an unexpected redirect. Check the API Base URL.")
    raise RequestError(f"QuickRouter returned HTTP {code}. Check the model ID, group and selected parameters.")


def retry_after_seconds(value: str | None) -> float:
    if not value:
        return 0.0
    value = value.strip()
    if value.isascii() and value.isdecimal():
        digits = value.lstrip("0")
        return float(digits or "0") if len(digits) <= 2 else float("inf")
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo is not None:
            return max(0.0, (date - datetime.now(timezone.utc)).total_seconds())
    except (OverflowError, TypeError, ValueError):
        pass
    return 0.0


def route_completion(
    primary: str, fallback_model: str | None, max_retries: int,
    attempt: Callable[[str], Iterator[Result]],
) -> Iterator[Result]:
    model, retries, wait_left = primary, 0, MAX_RETRY_WAIT
    while True:
        emitted = False
        network_failure = False
        try:
            for item in attempt(model):
                emitted = True
                yield item
            return
        except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError):
            network_failure = True
            failure = ConnectionError("Could not reach QuickRouter or the connection was interrupted.")
        except httpx.HTTPError:
            raise ConnectionError("The QuickRouter HTTP request could not be completed.") from None
        except QuickRouterError as error:
            failure = error
            network_failure = isinstance(error, IncompleteStreamError)
        if emitted:
            raise failure from None

        can_retry = network_failure or failure.status_code in RETRY_STATUSES
        can_fallback = network_failure or failure.status_code in FALLBACK_STATUSES
        retrying = can_retry and retries < max_retries
        if retrying:
            backoff = 0.5 * 2 ** retries
            retries += 1
        elif can_fallback and fallback_model and model == primary:
            model, retries, backoff = fallback_model, 0, 0.0
        else:
            raise failure from None
        delay = max(backoff, retry_after_seconds(failure.retry_after))
        if delay > wait_left:
            raise failure from None
        if delay:
            sleep(delay)
            wait_left -= delay


def decode_json(raw: str) -> dict:
    try:
        value = json.loads(raw)
    except ValueError:
        raise ServiceError("QuickRouter returned invalid JSON.") from None
    if not isinstance(value, dict) or "error" in value:
        raise ServiceError("QuickRouter returned an API error or invalid response structure.")
    return value


def validate_credentials(credentials: dict, model: str | None = None) -> None:
    name = model_id(model) if model is not None else None
    try:
        with client(credentials) as session:
            response = session.get("models")
            check(response)
            models = decode_json(response.text).get("data")
    except httpx.HTTPError:
        raise ConnectionError("Could not reach QuickRouter. Check the Dify plugin runner's HTTPS connection.") from None
    if not isinstance(models, list):
        raise ServiceError("QuickRouter did not return a valid model list.")
    if name and not any(isinstance(item, dict) and item.get("id") == name for item in models):
        raise RequestError("This model ID is absent from the API Key's model list. Check the spelling and model group in the console.")


def events(lines):
    data = []
    for line in lines:
        if not line:
            if data:
                yield "\n".join(data)
                data.clear()
        elif line == "data":
            data.append("")
        elif line.startswith("data:"):
            data.append(line.split(":", 1)[1].removeprefix(" "))
    if data:
        yield "\n".join(data)
