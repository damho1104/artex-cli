"""Artex HTTP 클라이언트."""

import http.client
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import replace
from typing import Any

from artex_cli import output, store
from artex_cli.errors import ApiError, CliError, LoginRequired, UsageError
from artex_cli.store import Credentials

TIMEOUT = 30
LONG_TIMEOUT = 60

EXAMPLE_URL = "http://artex.example.com:8787"
LOGIN_HINT = "터미널에서 로그인하세요: artex login"

_LOGIN_ERRORS = {
    401: "비밀번호가 맞지 않습니다.",
    403: "서버에 비밀번호가 아직 설정되지 않았습니다. Artex 웹 화면에서 먼저 설정하세요.",
    429: "로그인 실패가 많아 서버가 로그인을 잠시 막았습니다. "
    "30초에서 최대 10분까지 기다린 뒤 다시 시도하세요.",
    503: "서버의 데이터 저장소를 잠시 쓸 수 없습니다. 조금 뒤 다시 시도하세요.",
}


def normalize_url(raw: str) -> str:
    text = raw.strip()
    if not re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*://", text):
        text = "http://" + text
    # 입력에 비밀번호가 섞여 있을 수 있어 오류 메시지에 입력값을 넣지 않는다.
    invalid = UsageError(f"주소 형식이 올바르지 않습니다. 예: {EXAMPLE_URL}")
    try:
        parts = urllib.parse.urlsplit(text)
        host, port = parts.hostname, parts.port
    except ValueError:
        raise invalid from None
    if parts.scheme not in ("http", "https"):
        raise UsageError("http 또는 https 주소만 쓸 수 있습니다.")
    if "@" in parts.netloc:
        raise UsageError("주소에 사용자 이름이나 비밀번호를 넣을 수 없습니다.")
    if not host or port == 0:
        raise invalid
    if ":" in host:
        host = f"[{host}]"
    elif not re.fullmatch(r"[\w.-]+", host):
        raise invalid
    return f"{parts.scheme}://{host}" + (f":{port}" if port else "")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # urllib은 리다이렉트를 따라갈 때 Authorization 헤더를 다른 서버에도 보낸다.
    def redirect_request(self, *args: Any) -> None:
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _http_error(error: urllib.error.HTTPError) -> CliError:
    if 300 <= error.code < 400:
        location = error.headers.get("Location", "알 수 없음")
        return CliError(
            f"서버가 다른 주소로 옮기라고 답했습니다 (HTTP {error.code}): {location}\n"
            "이 주소로 다시 로그인하세요: artex login"
        )
    try:
        text = json.loads(error.read())["error"]
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
        text = error.reason
    return ApiError(error.code, f"Artex 오류 (HTTP {error.code}): {text}")


def _network_error(url: str, error: Exception, changes_state: bool) -> CliError:
    # urllib은 연결하거나 보내는 중에 난 오류만 URLError로 감싼다. 그 밖에는 이미 보낸 뒤다.
    sent = not isinstance(error, urllib.error.URLError)
    reason = error if sent else error.reason
    detail = "시간 초과" if isinstance(reason, TimeoutError) else str(reason)
    message = f"Artex 서버와 통신하지 못했습니다: {url} ({detail or type(reason).__name__})"
    dropped = isinstance(reason, TimeoutError | ConnectionError)
    if changes_state and (sent or dropped) and not isinstance(reason, ConnectionRefusedError):
        message += "\n요청이 이미 처리됐을 수 있습니다. 다시 실행하기 전에 결과를 먼저 확인하세요."
    return CliError(message)


def _send(
    url: str,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    body: Any = None,
    token: str | None = None,
    timeout: int = TIMEOUT,
    changes_state: bool = False,
) -> bytes:
    query = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None})
    headers = {"User-Agent": "artex-cli"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(  # noqa: S310 - 주소는 http/https로 확인된 값이다
        f"{url}{path}" + (f"?{query}" if query else ""), data=data, headers=headers, method=method
    )
    try:
        with _opener.open(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as e:
        with e:
            raise _http_error(e) from None
    except (OSError, http.client.HTTPException) as e:
        raise _network_error(url, e, changes_state) from e


def _parse(url: str, raw: bytes) -> Any:
    try:
        return json.loads(raw)
    except ValueError:
        raise CliError(f"서버가 JSON이 아닌 응답을 보냈습니다: {url}") from None


def login(url: str, password: str) -> str:
    body = {"username": "ARTEX", "password": password}
    try:
        raw = _send(url, "POST", "/api/auth/login", body=body, timeout=LONG_TIMEOUT)
    except ApiError as e:
        raise ApiError(e.status, _LOGIN_ERRORS.get(e.status, str(e))) from None
    data = _parse(url, raw)
    token = data.get("token") if isinstance(data, dict) else None
    if not isinstance(token, str) or not token:
        raise CliError(f"로그인 응답에 토큰이 없습니다: {url}")
    return token


def check_server(url: str) -> str:
    try:
        data = json.loads(_send(url, "GET", "/api/health"))
    except (ApiError, ValueError):
        data = None
    if not isinstance(data, dict) or data.get("service") != "artex":
        raise CliError(f"Artex 서버가 아닙니다: {url}")
    return str(data.get("version", ""))


class Client:
    def __init__(self, credentials: Credentials) -> None:
        self._credentials = credentials
        self.url = credentials.url

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return _parse(self.url, self._request("GET", path, params=params))

    def get_raw(self, path: str, params: dict[str, Any] | None = None) -> bytes:
        """보고서와 내보내기에만 쓰며, 만드는 데 오래 걸려 더 기다린다."""
        return self._request("GET", path, params=params, timeout=LONG_TIMEOUT)

    def post(self, path: str, body: Any) -> Any:
        return self._change("POST", path, body)

    def patch(self, path: str, body: Any) -> Any:
        return self._change("PATCH", path, body)

    def _change(self, method: str, path: str, body: Any) -> Any:
        # 본문이 비면 서버가 400을 돌려준다. 보낼 값이 없어도 {}를 보낸다.
        raw = self._request(method, path, body=body or {}, timeout=LONG_TIMEOUT, changes_state=True)
        return _parse(self.url, raw)

    def _request(self, method: str, path: str, **options: Any) -> bytes:
        if not self._credentials.token:
            self._renew()
        try:
            return _send(self.url, method, path, token=self._credentials.token, **options)
        except ApiError as e:
            if e.status != 401:
                raise
        # 401은 요청이 실행되지 않았다는 뜻이라 POST도 다시 보내도 된다.
        self._renew()
        try:
            return _send(self.url, method, path, token=self._credentials.token, **options)
        except ApiError as e:
            if e.status != 401:
                raise
            raise LoginRequired(f"서버가 로그인을 받아들이지 않습니다. {LOGIN_HINT}") from None

    def _renew(self) -> None:
        # 여러 명령이 동시에 만료를 만나면 하나만 로그인하고, 나머지는 기다렸다가 그 결과를 쓴다.
        # 저마다 로그인하면 비밀번호가 바뀌었을 때 실패가 한꺼번에 쌓여 IP가 막힌다.
        with store.lock():
            self._renew_locked()

    def _renew_locked(self) -> None:
        stored = store.load()
        if stored and stored.url != self.url:
            stored = None
        current = stored or self._credentials
        if current.token and current.token != self._credentials.token:
            # 다른 프로세스가 이미 새 토큰을 받아 두었다.
            self._credentials = current
            return
        if not current.password:
            raise LoginRequired(f"로그인이 만료됐습니다. {LOGIN_HINT}")
        try:
            token = login(self.url, current.password)
        except ApiError as e:
            if e.status != 401:
                raise
            self._forget_password(current.password)
            raise LoginRequired(f"저장된 비밀번호가 더 이상 맞지 않습니다. {LOGIN_HINT}") from None
        self._credentials = replace(current, token=token)
        if stored:
            try:
                store.save(self._credentials)
            except CliError as e:
                output.warn(str(e))

    def _forget_password(self, tried: str) -> None:
        # 서버는 로그인에 5번 실패한 IP를 막고, 같은 공유기를 쓰는 사람은 이 횟수를 함께 쓴다.
        # 틀린 비밀번호를 남겨 두면 명령을 실행할 때마다 실패가 쌓인다.
        stored = store.load()
        if stored and stored.url == self.url and stored.password == tried:
            try:
                store.save(Credentials(self.url))
            except CliError as e:
                output.warn(str(e))


def connect() -> Client:
    credentials = store.load()
    if not credentials or not (credentials.token or credentials.password):
        raise LoginRequired(f"로그인이 필요합니다. {LOGIN_HINT}")
    return Client(credentials)
