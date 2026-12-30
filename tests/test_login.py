import sys

import pytest
from conftest import Stdin
from fake_artex import DROP, VERSION, FakeArtex, Reply, json_reply

from artex_cli import store

LOGIN = ("POST", "/api/auth/login")
HEALTH = ("GET", "/api/health")


def saved_file() -> bytes | None:
    return store.path().read_bytes() if store.path().exists() else None


def test_terminal_login_asks_for_address_and_password(server, run, terminal):
    terminal.answers = [f"{server.url}/login"]
    terminal.passwords = [server.password]
    result = run("login")
    assert result.code == 0
    assert "Artex 주소: " in result.out  # 저장된 주소가 없으면 기본값도 없다
    assert f"로그인했습니다: {server.url} (Artex {VERSION})" in result.out
    assert str(store.path()) in result.out
    assert server.password not in result.text
    assert result.err == ""  # http여도 경고하지 않는다

    credentials = store.load()
    assert (credentials.url, credentials.password) == (server.url, server.password)
    assert run("status").code == 0
    assert len(server.logins) == 1


def test_enter_accepts_the_saved_address(artex, run, terminal):
    terminal.answers = [""]
    terminal.passwords = [artex.password]
    result = run("login")
    assert result.code == 0
    assert artex.url in result.out.split("로그인했습니다")[0]


def test_first_login_needs_an_address(run, terminal, refused_hosts):
    terminal.answers = [""]
    result = run("login")  # 비밀번호를 물으면 실패한다
    assert result.code == 2
    assert "--url" in result.err
    assert refused_hosts == []


def test_url_option_skips_the_address_question(server, run, terminal):
    terminal.passwords = [server.password]
    assert run("login", "--url", server.url).code == 0


def test_login_sends_the_fixed_user_and_no_token(artex, run, terminal):
    terminal.passwords = [artex.password]
    assert run("login", "--url", artex.url).code == 0
    [login] = artex.logins
    assert login.json == {"username": "ARTEX", "password": artex.password}
    assert all("authorization" not in r.headers for r in artex.sent(*HEALTH) + artex.logins)


@pytest.mark.parametrize(
    "health",
    [
        json_reply({"ok": True, "service": "grafana", "version": "1"}),
        json_reply(["artex"]),
        Reply(200, b"<html>hello</html>", "text/html"),
        Reply(404, b"404 page not found\n", "text/plain"),
        DROP,
    ],
)
def test_other_servers_never_get_the_password(server, run, terminal, health):
    server.replies[HEALTH] = health
    result = run("login", "--url", server.url)  # 비밀번호를 물으면 실패한다
    assert result.code == 1
    assert result.err.startswith("오류: ")
    assert server.logins == []
    assert saved_file() is None


def test_bad_address(run, terminal):
    assert run("login", "--url", "ftp://artex.test").code == 2


@pytest.mark.parametrize("logged_in", [False, True])
def test_wrong_password_changes_nothing(server, run, terminal, logged_in):
    if logged_in:
        store.save(store.Credentials(server.url, server.password, server.token()))
    before = saved_file()
    terminal.passwords = ["wrong password"]
    result = run("login", "--url", server.url)
    assert result.code in (1, 3)
    assert result.err.startswith("오류: ")
    assert "wrong password" not in result.text
    assert saved_file() == before
    assert len(server.logins) == 1


@pytest.mark.parametrize("trouble", ["blocked", "not initialized", "db down"])
def test_refused_login_keeps_the_saved_one(artex, run, terminal, trouble):
    if trouble == "blocked":
        artex.block_logins()
    artex.initialized = trouble != "not initialized"
    artex.db_down = trouble == "db down"
    before = saved_file()
    terminal.passwords = [artex.password]
    assert run("login", "--url", artex.url).code == 1
    assert saved_file() == before
    assert len(artex.logins) == 1


def test_empty_password_in_terminal(server, run, terminal):
    terminal.passwords = [""]
    assert run("login", "--url", server.url).code == 2
    assert server.logins == []


@pytest.mark.parametrize("with_url", [False, True])
def test_refuses_to_prompt_without_a_terminal(server, run, monkeypatch, with_url):
    def forbidden(*_args):
        raise AssertionError("터미널이 아니면 묻지 않는다")

    monkeypatch.setattr("builtins.input", forbidden)
    monkeypatch.setattr("getpass.getpass", forbidden)
    result = run("login", *(["--url", server.url] if with_url else []))
    assert result.code == 2
    assert "artex login" in result.err
    assert server.requests == []


@pytest.mark.parametrize(
    ("typed", "password"),
    [
        ("correct horse\n", "correct horse"),
        ("correct horse", "correct horse"),
        (" 앞뒤 공백 \n", " 앞뒤 공백 "),
        ("newline\n\n", "newline\n"),
        ("windows\r\n", "windows"),
    ],
)
def test_password_from_stdin(run, monkeypatch, typed, password):
    with FakeArtex(password) as server:
        monkeypatch.setattr(sys, "stdin", Stdin(typed))
        result = run("login", "--url", server.url, "--password-stdin")
        assert result.code == 0
        assert password.strip() not in result.text
        assert store.load().password == password


def test_password_from_stdin_uses_the_saved_address(artex, run, monkeypatch):
    monkeypatch.setattr(sys, "stdin", Stdin(artex.password + "\n"))
    assert run("login", "--password-stdin").code == 0
    assert len(artex.logins) == 1


def test_first_password_from_stdin_needs_an_address(run, monkeypatch, refused_hosts):
    monkeypatch.setattr(sys, "stdin", Stdin("anything\n"))
    result = run("login", "--password-stdin")
    assert result.code == 2
    assert "--url" in result.err
    assert refused_hosts == []


@pytest.mark.parametrize("typed", ["", "\n"])
def test_empty_password_from_stdin(server, run, monkeypatch, typed):
    monkeypatch.setattr(sys, "stdin", Stdin(typed))
    assert run("login", "--url", server.url, "--password-stdin").code == 2
    assert server.logins == []


def test_there_is_no_password_option(server, run, terminal):
    assert run("login", "--url", server.url, "--password", "x").code == 2
    assert server.requests == []


def test_login_repairs_a_corrupt_file(server, run, terminal):
    store.path().parent.mkdir()
    store.path().write_text("{broken")
    assert run("status").code == 1
    terminal.passwords = [server.password]
    assert run("login", "--url", server.url).code == 0
    assert run("status").code == 0


def test_logout(artex, run):
    assert run("logout").code == 0
    assert not store.path().exists()
    assert run("logout").code == 0
    assert run("status").code == 3
    assert artex.requests == []


def test_logout_removes_a_corrupt_file(run):
    store.path().parent.mkdir()
    store.path().write_text("{broken")
    assert run("logout").code == 0
    assert not store.path().exists()


def test_status(artex, run):
    artex.add_finding(1, severity="critical")
    artex.add_finding(2, severity="low")
    result = run("status")
    assert result.code == 0
    assert artex.url in result.out
    assert VERSION in result.out
    assert "2" in result.out.replace(artex.url, "").replace(VERSION, "")

    status = run("status", "--json").json
    assert status.keys() == {"url", "version", "logged_in", "findings"}
    assert (status["url"], status["version"]) == (artex.url, VERSION)
    assert status["logged_in"] is True
    assert status["findings"]["total"] == 2
    assert status["findings"]["critical"] == 1


def test_status_when_logged_out(run):
    result = run("status", "--json")
    assert result.code == 3
    assert result.out == ""
    assert "artex login" in result.err


@pytest.mark.parametrize("answer", [{}, {"token": ""}, {"token": 5}, ["token"], None])
def test_login_answer_without_a_token(server, run, terminal, answer):
    server.replies[LOGIN] = json_reply(answer)
    terminal.passwords = [server.password]
    result = run("login", "--url", server.url)
    assert result.code == 1
    assert "토큰이 없습니다" in result.err
    assert saved_file() is None


def test_password_from_stdin_that_is_not_utf8(server, run, monkeypatch):
    """깨진 비밀번호를 보내면 로그인 실패가 쌓여 같은 IP의 동료까지 막힌다."""
    monkeypatch.setattr(sys, "stdin", Stdin("비밀번호\n".encode("cp949")))
    result = run("login", "--url", server.url, "--password-stdin")
    assert result.code == 2
    assert "UTF-8" in result.err
    assert server.logins == []
