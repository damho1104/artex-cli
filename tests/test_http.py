import errno
import http.client
import socket
import threading

import pytest
from fake_artex import DROP, HANG, FakeArtex, Reply, json_reply

from artex_cli import api, store
from artex_cli.errors import ApiError, CliError

TASKS = ("GET", "/api/tasks")
CREATE = ["task", "create", "--target", "https://t.example.com", "--description", "점검", "--yes"]


@pytest.fixture
def other():
    with FakeArtex() as server:
        yield server


@pytest.fixture
def timeouts(monkeypatch):
    """CLI가 정한 제한 시간을 기록하고, 실제로는 짧게 기다린다."""
    seen: list[float] = []
    real = socket.create_connection

    def connect(address, timeout=None, *args, **kwargs):
        seen.append(timeout)
        return real(address, 0.3, *args, **kwargs)

    monkeypatch.setattr(socket, "create_connection", connect)
    return seen


# --- 리다이렉트


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_redirect_is_not_followed(artex, other, run, status):
    target = f"{other.url}/api/tasks"
    artex.replies[TASKS] = Reply(status, headers={"Location": target})
    result = run("task", "list")
    assert result.code == 1
    assert other.url in result.err
    assert "artex login" in result.err
    assert other.requests == []  # Authorization이 다른 서버로 가지 않는다


@pytest.mark.parametrize("status", [302, 307, 308])
def test_password_does_not_follow_a_redirect(server, other, status):
    target = f"{other.url}/api/auth/login"
    server.replies["POST", "/api/auth/login"] = Reply(status, headers={"Location": target})
    with pytest.raises(CliError):
        api.login(server.url, server.password)
    assert other.requests == []


def test_changing_request_does_not_follow_a_redirect(artex, other, run):
    target = f"{other.url}/api/tasks"
    artex.replies["POST", "/api/tasks"] = Reply(307, headers={"Location": target})
    assert run(*CREATE).code == 1
    assert other.requests == []


# --- 요청 모양


def test_token_is_sent_only_in_the_header(artex, run):
    token = store.load().token
    artex.add_task(7)
    artex.add_finding(3)
    for argv in (["task", "show", "7"], ["finding", "list"], ["finding", "show", "3"]):
        assert run(*argv).code == 0
    assert artex.requests
    for request in artex.requests:
        assert request.headers["authorization"] == f"Bearer {token}"
        assert request.headers["user-agent"] == "artex-cli"
        assert token not in request.path + request.raw_query


def test_client_methods(artex):
    artex.add_task(7)
    artex.add_finding(3)
    client = api.connect()
    client.get(
        "/api/exploration/findings", {"page": 1, "limit": 5, "q": "a&b=한글", "status": None}
    )
    query = artex.requests[-1].query
    assert query == {"page": "1", "limit": "5", "q": "a&b=한글"}  # None은 보내지 않는다

    assert isinstance(client.get_raw("/api/report", {"task": "7"}), bytes)
    assert client.patch("/api/exploration/findings/3", {"status": "fixed"})["status"] == "fixed"
    assert client.post("/api/exploration/findings/3/retests", {})["created"] is True
    assert artex.requests[-1].json == {}


def test_api_error_has_the_status(artex):
    with pytest.raises(ApiError) as caught:
        api.connect().get("/api/tasks/99")
    assert caught.value.status == 404


# --- 오류 응답


def test_server_error_text_is_shown(artex, run):
    artex.replies[TASKS] = json_reply({"error": "데이터베이스 오류"}, 500)
    result = run("task", "list")
    assert result.code == 1
    assert result.out == ""
    assert "Artex 오류 (HTTP 500): 데이터베이스 오류" in result.err


@pytest.mark.parametrize(
    "body",
    [
        b"<html><body>nginx says no</body></html>",
        b"\xff\xfe\x00",
        b"",
        b"[]",
        b'{"error": {"code": 1}}',
    ],
)
def test_unusual_error_body(artex, run, body):
    artex.replies[TASKS] = Reply(502, body, "text/html")
    result = run("task", "list")
    assert result.code == 1
    assert "502" in result.err
    assert "nginx" not in result.err


@pytest.mark.parametrize("body", [b"<!doctype html><title>ARTEX</title>", b"", b"\xff"])
def test_success_that_is_not_json(artex, run, body):
    artex.replies[TASKS] = Reply(200, body, "text/html")
    result = run("task", "list")
    assert result.code == 1
    assert result.err.startswith("오류: ")


# --- 네트워크 오류


def test_unreachable_server(run):
    with socket.create_server(("127.0.0.1", 0)) as unused:
        url = f"http://127.0.0.1:{unused.getsockname()[1]}"
    store.save(store.Credentials(url, "password", "token"))
    result = run("task", "list")
    assert result.code == 1
    assert url in result.err
    assert "처리됐을 수" not in run(*CREATE).err  # 연결도 못 했으니 처리됐을 리 없다


def test_unknown_host(run):
    store.save(store.Credentials("http://artex.invalid:8787", "password", "token"))
    result = run("task", "list")
    assert result.code == 1
    assert "http://artex.invalid:8787" in result.err


def test_https_address_of_a_plain_http_server(run):
    def answer_in_plain_text(listener):
        connection, _ = listener.accept()
        with connection:
            connection.recv(1)
            connection.sendall(b"HTTP/1.0 400 Bad Request\r\n\r\n")
            connection.recv(65536)

    with socket.create_server(("127.0.0.1", 0)) as listener:
        thread = threading.Thread(target=answer_in_plain_text, args=(listener,), daemon=True)
        thread.start()
        url = f"https://127.0.0.1:{listener.getsockname()[1]}"
        store.save(store.Credentials(url, "password", "token"))
        result = run("task", "list")
        thread.join(5)
    assert result.code == 1
    assert url in result.err


def test_dropped_read(artex, run):
    artex.replies[TASKS] = DROP
    result = run("task", "list")
    assert result.code == 1
    assert artex.url in result.err


@pytest.mark.parametrize("trouble", [DROP, HANG], ids=["drop", "timeout"])
def test_lost_answer_to_a_changing_request(artex, run, timeouts, trouble):
    artex.replies["POST", "/api/tasks"] = trouble
    artex.replies[TASKS] = trouble
    created = run(*CREATE)
    listed = run("task", "list")
    assert (created.code, listed.code) == (1, 1)
    assert artex.url in created.err
    # 이미 처리됐을 수 있으니 다시 하기 전에 확인하라고 알린다. 조회에는 필요 없는 말이다.
    assert "확인" in created.err
    assert len(created.err) > len(listed.err)
    assert len(artex.sent("POST", "/api/tasks")) == 1  # 멋대로 다시 보내지 않는다


def test_network_lost_while_waiting_for_the_answer(artex, run, monkeypatch):
    def down(*_args):
        raise OSError(errno.ENETDOWN, "Network is down")

    monkeypatch.setattr(http.client.HTTPConnection, "getresponse", down)
    assert "처리됐을 수" in run(*CREATE).err
    assert "처리됐을 수" not in run("task", "list").err


def test_time_limits(artex, run, timeouts, tmp_path):
    artex.add_task(7)
    artex.add_finding(3)
    limits = {
        ("task", "coverage", "7"): 30,
        ("company", "list"): 30,
        ("task", "pause", "7"): 60,
        ("task", "report", "7"): 60,
        ("finding", "export", "--format", "csv", "-o", str(tmp_path / "a.csv")): 60,
    }
    for argv, limit in limits.items():
        timeouts.clear()
        assert run(*argv).code == 0
        assert set(timeouts) == {limit}, argv


def test_wrong_method_and_unknown_path_are_plain_text(artex):
    client = api.connect()
    for call in (lambda: client.get("/api/nothing"), lambda: client.patch("/api/tasks", {})):
        with pytest.raises(ApiError) as caught:
            call()
        assert caught.value.status in (404, 405)
