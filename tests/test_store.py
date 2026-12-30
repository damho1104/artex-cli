import errno
import os
import stat
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from artex_cli import store
from artex_cli.errors import CliError

CREDENTIALS = store.Credentials("http://artex.test:8787", "비밀 pass", "tok.en")


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_path_prefers_own_variable_then_xdg_then_home(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert store.path() == tmp_path / "config" / "credentials.json"

    monkeypatch.setenv("ARTEX_CONFIG_DIR", "")
    assert store.path() == tmp_path / "xdg" / "artex" / "credentials.json"

    monkeypatch.setenv("XDG_CONFIG_HOME", "")
    assert store.path() == tmp_path / "home" / ".config" / "artex" / "credentials.json"


def test_path_on_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("ARTEX_CONFIG_DIR", "")
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    assert store.path() == tmp_path / "appdata" / "artex" / "credentials.json"


def test_load_without_file():
    assert store.load() is None


@pytest.mark.parametrize("credentials", [CREDENTIALS, store.Credentials("http://artex.test")])
def test_round_trip(credentials):
    store.save(credentials)
    assert store.load() == credentials


def test_clear():
    assert store.clear() is False
    store.save(CREDENTIALS)
    assert store.clear() is True
    assert store.load() is None


@pytest.mark.skipif(os.name == "nt", reason="POSIX 권한")
def test_file_is_private_even_with_open_umask(config_dir):
    before = os.umask(0)
    try:
        store.save(CREDENTIALS)
    finally:
        os.umask(before)
    assert mode(store.path()) == 0o600
    assert mode(config_dir) == 0o700


@pytest.mark.skipif(os.name == "nt", reason="POSIX 권한")
def test_save_tightens_an_existing_open_file():
    store.save(CREDENTIALS)
    store.path().chmod(0o644)
    store.save(CREDENTIALS)
    assert mode(store.path()) == 0o600


def test_failed_save_keeps_the_old_file_and_leaves_no_copy(config_dir, monkeypatch):
    store.save(CREDENTIALS)

    def refuse(*_args, **_kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises((OSError, CliError)):
        store.save(store.Credentials("http://other.test", "new password"))
    assert store.load() == CREDENTIALS
    assert [entry.name for entry in config_dir.iterdir()] == ["credentials.json"]


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b'{"url": "http://artex.test", "password": "hunter2"',
        b"[]",
        b"null",
        b"\xff\xfe\x00hunter2",
        b'{"password": "hunter2"}',
        b'{"url": 5, "password": "hunter2"}',
        b'{"url": "file:///etc/hosts", "password": "hunter2"}',
        b'{"url": "http://artex.test", "password": ["hunter2"]}',
        b'{"url": "http://artex.test", "password": "hunter2", "token": 5}',
    ],
)
def test_corrupt_file(config_dir, content):
    config_dir.mkdir()
    store.path().write_bytes(content)
    with pytest.raises(CliError) as caught:
        store.load()
    message = str(caught.value)
    assert str(store.path()) in message
    assert "artex login" in message
    assert "hunter2" not in message


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="읽기 권한을 뺏을 수 없다")
def test_unreadable_file():
    store.save(CREDENTIALS)
    store.path().chmod(0)
    with pytest.raises(CliError, match="artex login"):
        store.load()


def test_repr_hides_secrets():
    shown = f"{CREDENTIALS!r} {CREDENTIALS}"
    assert "http://artex.test:8787" in shown
    assert "비밀 pass" not in shown
    assert "tok.en" not in shown


def test_failed_clear(monkeypatch):
    store.save(CREDENTIALS)

    def refuse(*_args, **_kwargs):
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(Path, "unlink", refuse)
    with pytest.raises(CliError) as caught:
        store.clear()
    assert str(store.path()) in str(caught.value)


def test_lock_lets_one_in_at_a_time():
    store.save(CREDENTIALS)
    entered = threading.Event()

    def enter():
        with store.lock():
            entered.set()

    waiting = threading.Thread(target=enter)
    with store.lock():
        waiting.start()
        assert not entered.wait(0.2)
    assert entered.wait(5)
    waiting.join()


def test_lock_is_released_after_an_error():
    store.save(CREDENTIALS)
    with pytest.raises(CliError), store.lock():
        raise CliError("실패")
    done = threading.Event()

    def enter():
        with store.lock():
            done.set()

    threading.Thread(target=enter, daemon=True).start()
    assert done.wait(5)


def test_lock_before_the_first_login(config_dir):
    with store.lock():
        store.save(CREDENTIALS)
    assert store.load() == CREDENTIALS


def test_lock_does_not_create_the_folder(config_dir):
    with store.lock():
        pass
    assert not config_dir.exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX 권한")
def test_lock_file_is_private():
    store.save(CREDENTIALS)
    before = os.umask(0)
    try:
        with store.lock():
            pass
    finally:
        os.umask(before)
    assert mode(store.path().with_name(".lock")) == 0o600


@pytest.mark.skipif(os.name == "nt", reason="fcntl이 없다")
def test_drive_without_lock_support(monkeypatch):
    store.save(CREDENTIALS)

    def unsupported(*_args):
        raise OSError(errno.ENOTSUP, "Operation not supported")

    monkeypatch.setattr(store.fcntl, "flock", unsupported)
    with store.lock():
        assert store.load() == CREDENTIALS


def test_lock_wait_has_a_limit(monkeypatch):
    """서버가 응답하지 않으면 앞선 명령이 잠금을 오래 쥔다. 뒤의 명령이 끝없이 밀리면 안 된다."""
    store.save(CREDENTIALS)
    monkeypatch.setattr(store, "LOCK_TIMEOUT", 0.1)
    with store.lock(), pytest.raises(CliError, match="다른 artex 명령"), store.lock():
        pytest.fail("잠금이 두 번 잡혔다")
    with store.lock():  # 실패한 쪽이 잠금을 남기지 않는다
        pass


def test_windows_drive_without_lock_support(monkeypatch):
    def locking(*_args):
        raise OSError(errno.EINVAL, "Invalid argument")

    def forbidden(_seconds):
        raise AssertionError("다시 시도해도 소용없다")

    fake = SimpleNamespace(LK_NBLCK=2, locking=locking)
    monkeypatch.setattr(store, "msvcrt", fake, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(store.time, "sleep", forbidden)
    store._wait_for_lock(0)


def test_windows_lock_waits_its_turn(monkeypatch):
    """Windows에는 끝까지 기다리는 잠금이 없어 될 때까지 다시 시도한다."""
    busy = PermissionError(errno.EACCES, "Permission denied")
    answers = [busy, busy, None]
    naps = []

    def locking(_fd, _mode, _size):
        if answer := answers.pop(0):
            raise answer

    fake = SimpleNamespace(LK_NBLCK=2, locking=locking)
    monkeypatch.setattr(store, "msvcrt", fake, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(store.time, "sleep", naps.append)
    store._wait_for_lock(0)
    assert answers == []
    assert len(naps) == 2
