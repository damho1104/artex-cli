"""토큰이 만료되거나 무효가 됐을 때의 자동 재로그인."""

import contextlib
import os
import subprocess
import sys
import time

import pytest
from conftest import Stdin
from fake_artex import FakeArtex, json_reply

from artex_cli import api, store
from artex_cli.errors import CliError, LoginRequired

TASKS = ("GET", "/api/tasks")


@pytest.fixture
def expired(server):
    """비밀번호는 맞지만 토큰이 만료된 상태."""
    store.save(store.Credentials(server.url, server.password, server.expired_token()))
    return server


def works(server: FakeArtex, token: str | None) -> bool:
    return token is not None and server._valid(token)


def test_expired_token_is_renewed_and_saved(expired, run):
    assert run("task", "list").code == 0
    assert len(expired.logins) == 1
    assert len(expired.sent(*TASKS)) == 2
    credentials = store.load()
    assert works(expired, credentials.token)
    assert credentials.password == expired.password

    assert run("task", "list").code == 0
    assert len(expired.logins) == 1


def test_password_without_token_logs_in_first(server, run):
    store.save(store.Credentials(server.url, server.password))
    assert run("task", "list").code == 0
    assert [(r.method, r.path) for r in server.requests] == [("POST", "/api/auth/login"), TASKS]
    assert works(server, store.load().token)


@pytest.mark.parametrize("saved", [False, True])
def test_nothing_to_log_in_with(server, run, saved):
    if saved:
        store.save(store.Credentials(server.url))
    result = run("task", "list")
    assert result.code == 3
    assert "artex login" in result.err
    assert server.requests == []


def test_expired_token_without_password(server, run):
    store.save(store.Credentials(server.url, token=server.expired_token()))
    assert run("task", "list").code == 3
    assert server.logins == []


def test_changing_request_is_repeated_after_login(expired, run):
    task = expired.add_task(7)
    assert run("task", "pause", "7").code == 0
    assert task["status"] == "paused"
    bodies = [r.json for r in expired.sent("POST", "/api/tasks/7/control")]
    assert bodies == [{"action": "pause"}] * 2  # 첫 번째는 401로 실행되지 않았다


def test_token_renewed_by_another_process_is_used(expired):
    client = api.connect()
    renewed = expired.token()
    store.save(store.Credentials(expired.url, expired.password, renewed))
    assert client.get("/api/tasks") == {"tasks": [], "active": ""}
    assert expired.logins == []
    assert store.load().token == renewed


def test_token_of_another_server_is_not_used(expired):
    client = api.connect()
    store.save(store.Credentials("http://other.test:8787", "other password", "other-token"))
    with contextlib.suppress(CliError):
        client.get("/api/tasks")
    sent = [r.headers.get("authorization", "") + r.body.decode() for r in expired.requests]
    assert not any("other-token" in text or "other password" in text for text in sent)


def test_changed_password_is_tried_once_and_forgotten(artex, run):
    old = artex.password
    artex.set_password("brand new password")
    result = run("task", "list")
    assert result.code == 3
    assert "저장된 비밀번호가 더 이상 맞지 않습니다" in result.err
    assert "artex login" in result.err
    assert old not in result.text
    assert store.load() == store.Credentials(artex.url)

    assert run("task", "list").code == 3
    assert len(artex.logins) == 1  # 공용 IP가 차단되지 않게 두 번 시도하지 않는다


def test_password_saved_meanwhile_is_not_removed(artex, run):
    artex.set_password("brand new password")
    fresh = store.Credentials(artex.url, "brand new password")
    # 옛 비밀번호로 로그인하는 사이에 다른 프로세스가 새 비밀번호를 저장한다.
    artex.before["POST", "/api/auth/login"] = lambda: store.save(fresh)
    run("task", "list")
    assert store.load().password == "brand new password"


def test_blocked_login_keeps_the_password(expired, run):
    expired.block_logins()
    before = store.load()
    result = run("task", "list")
    assert result.code == 1
    assert "10분" in result.err.replace(" ", "")
    assert store.load() == before
    assert len(expired.logins) == 1


def test_uninitialized_server_keeps_the_password(expired, run):
    expired.initialized = False
    before = store.load()
    assert run("task", "list").code == 1
    assert store.load() == before


def test_database_outage_keeps_everything(artex, run):
    # DB가 끊기면 멀쩡한 토큰도 401이 되고 로그인은 503이 된다.
    artex.db_down = True
    before = store.load()
    assert run("task", "list").code == 1
    assert store.load() == before

    artex.db_down = False
    assert run("task", "list").code == 0


def test_second_401_stops(artex, run):
    artex.replies[TASKS] = json_reply({"error": "Authentication is required"}, 401)
    assert run("task", "list").code == 3
    assert len(artex.logins) == 1
    assert len(artex.sent(*TASKS)) == 2
    assert store.load().password == artex.password


def test_failing_save_only_warns(expired, run, monkeypatch):
    expired.add_task(7, name="야간 점검")

    def refuse(*_args, **_kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", refuse)
    result = run("task", "list")
    assert result.code == 0
    assert "야간 점검" in result.out
    assert len(result.err.strip().splitlines()) == 1
    assert expired.password not in result.err


def test_errors_never_carry_the_password(artex):
    old = artex.password
    artex.set_password("brand new password")
    client = api.connect()
    with pytest.raises(LoginRequired) as caught:
        client.get("/api/tasks")
    assert old not in f"{caught.value!r} {caught.value} {client!r}"


def _start(*argv):
    return subprocess.Popen(  # noqa: S603
        [sys.executable, "-m", "artex_cli", *argv],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def test_parallel_commands_try_a_changed_password_only_once(server):
    """동시에 실행한 명령이 저마다 틀린 비밀번호를 보내면 같은 IP의 동료까지 막힌다."""
    store.save(store.Credentials(server.url, "old-password", server.expired_token()))
    server.login_delay = 0.5
    running = [_start("task", "list") for _ in range(6)]
    for process in running:
        process.communicate(timeout=20)
    assert [p.returncode for p in running] == [3] * 6
    assert len(server.logins) == 1


def test_parallel_commands_share_one_renewed_token(expired):
    expired.login_delay = 0.5
    running = [_start("task", "list") for _ in range(6)]
    for process in running:
        process.communicate(timeout=20)
    assert [p.returncode for p in running] == [0] * 6
    assert len(expired.logins) == 1


def _wait_for_login(server):
    deadline = time.monotonic() + 10
    while not server.logins:
        assert time.monotonic() < deadline
        time.sleep(0.02)


def test_logout_during_renewal_stays_logged_out(expired, run):
    expired.login_delay = 0.5
    renewing = _start("task", "list")
    _wait_for_login(expired)
    assert run("logout").code == 0
    renewing.communicate(timeout=20)
    assert store.load() is None


def test_login_to_another_server_during_renewal_is_kept(expired, run, monkeypatch):
    with FakeArtex() as other:
        expired.login_delay = 0.5
        renewing = _start("task", "list")
        _wait_for_login(expired)
        monkeypatch.setattr(sys, "stdin", Stdin(other.password))
        assert run("login", "--url", other.url, "--password-stdin").code == 0
        renewing.communicate(timeout=20)
        assert store.load().url == other.url


def test_wrong_password_in_a_read_only_folder_only_warns(server, run, monkeypatch):
    store.save(store.Credentials(server.url, "old-password", server.expired_token()))

    def refuse(_credentials):
        raise CliError("로그인 정보를 저장할 수 없습니다")

    monkeypatch.setattr(store, "save", refuse)
    result = run("task", "list")
    assert result.code == 3
    assert "경고: 로그인 정보를 저장할 수 없습니다" in result.err
    assert "artex login" in result.err


def test_other_error_after_the_new_login_is_shown(expired, run):
    broken = json_reply({"error": "list failed"}, 500)
    expired.before["POST", "/api/auth/login"] = lambda: expired.replies.update({TASKS: broken})
    result = run("task", "list")
    assert result.code == 1
    assert "list failed" in result.err
    assert len(expired.logins) == 1
