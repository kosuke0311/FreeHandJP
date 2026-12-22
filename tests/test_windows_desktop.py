"""Windows desktop process boundaries, exercised without a model account."""
import os
import runpy
import subprocess
import time
from pathlib import Path

import pytest

from freehand import daemon, gitflow, server, session, workbench
from freehand.runtime import osutil
from freehand.terminals import Terminal
from repl_driver import wait_until


native_windows = pytest.mark.skipif(os.name != "nt", reason="requires native Windows and Git for Windows")


@native_windows
def test_short_lived_connections_deliver_the_last_reply(tmp_path):
    from test_server import Client

    client = Client(tmp_path)
    try:
        state = {"url": client.base, "token": client.hub.token}
        # A single request often succeeds even when shutdown races the reader.
        for width in range(250, 282):
            assert daemon._call(state, "/api/ping")["version"]
            status, reply = client.request("/api/workbench/state", {"changes": {"freehand.sideWidth": str(width)}})
            assert status == 200 and reply == {"ok": True}
            # An early rejection leaves a body in flight when the server sends its last response.
            status, reply = client.request("/api/workbench/state", {"padding": "x" * 16384}, token=False)
            assert status == 403 and reply["code"] == "forbidden"
        for _ in range(8):
            assert client.raw("/app.js")[1] == server.STATIC["/app.js"][0]
    finally:
        client.close()


@native_windows
def test_desktop_service_owns_a_hidden_console_for_its_children(tmp_path, monkeypatch):
    popen = subprocess.Popen

    def launch(command, **kwargs):
        flags = kwargs["creationflags"]
        assert flags & subprocess.CREATE_NO_WINDOW
        assert not flags & (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_CONSOLE)
        assert flags & subprocess.CREATE_NEW_PROCESS_GROUP
        return popen(command, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", launch)
    daemon.ensure(tmp_path)
    state = daemon.read_state()
    try:
        (tmp_path / "example.txt").write_text("ok")
        assert "example.txt" in daemon._call(state, "/api/files")["files"]
        assert daemon.ensure(tmp_path)["reused"]
    finally:
        daemon._call(state, "/api/shutdown", {})
        wait_until(lambda: daemon.read_state() is None, what="desktop service shutdown")


@native_windows
def test_file_mentions_accept_windows_paths_and_match_git_spelling(tmp_path):
    from test_server import Client

    (tmp_path / "src" / "lib").mkdir(parents=True)
    (tmp_path / "src" / "lib" / "cart.py").touch()
    client = Client(tmp_path)
    try:
        for use_git in (False, True):
            if use_git:
                subprocess.run(["git", "init", "-q", str(tmp_path)], check=True,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            for query in ("src%5Clib%5Ccart", "src/lib/cart"):
                assert client.request("/api/files?q=" + query) == (200, {"files": ["src/lib/cart.py"]})
    finally:
        client.close()


@native_windows
def test_refreshing_project_git_status_starts_hidden_processes(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    popen = subprocess.Popen
    flags = []

    def observe(*args, **kwargs):
        flags.append(kwargs.get("creationflags", 0))
        return popen(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", observe)
    assert session.git_root(tmp_path) == tmp_path.resolve()
    assert gitflow.summary(tmp_path, pr=False)["repo"]
    assert len(flags) > 1 and all(flag & subprocess.CREATE_NO_WINDOW for flag in flags)


@native_windows
def test_session_lock_can_be_probed_without_releasing_its_owner(tmp_path):
    path = session.session_lock_path(tmp_path)
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("a+") as owner:
        osutil.lock(owner)
        assert workbench.locked(tmp_path)
        assert workbench.locked(tmp_path)
    assert not workbench.locked(tmp_path)


@native_windows
def test_git_bash_timeout_stops_the_child(tmp_path):
    script = "touch started; (sleep 3; touch leaked) & wait"
    env = osutil.bash_env(dict(os.environ))
    proc = osutil.popen(osutil.bash_argv(osutil.find_bash(), script, env), cwd=tmp_path, env=env)
    try:
        wait_until((tmp_path / "started").exists, what="Git Bash in project directory")
    finally:
        osutil.kill_tree(proc)
    assert proc.wait(timeout=5) != 0
    time.sleep(3.2)
    assert not (tmp_path / "leaked").exists()


@native_windows
def test_integrated_terminal_runs_in_selected_folder_and_reports_exit(tmp_path, monkeypatch):
    monkeypatch.delenv("SHELL", raising=False)
    folder = tmp_path / "work 日本語"
    folder.mkdir()
    term = Terminal(folder, "session")
    try:
        term.resize(35, 110)
        term.write("echo $((6*7)) > result.txt; cat result.txt\r")
        wait_until(lambda: "42" in term.read()["output"], what="ConPTY command output")
        assert (folder / "result.txt").read_text().strip() == "42"
        term.write("exit 7\r")
        wait_until(lambda: term.process.poll() is not None, what="terminal exit")
        assert term.read()["exit"] == 7
    finally:
        term.close()


@pytest.mark.parametrize("present", [True, False])
def test_windows_bundle_includes_the_build_pythons_rejected_cas(tmp_path, monkeypatch, present):
    import ssl
    hook = Path(__file__).resolve().parents[1] / "desktop/scripts/pyinstaller-hooks/hook-freehand.py"
    monkeypatch.setattr(ssl, "__file__", str(tmp_path / "ssl.py"))
    pem = tmp_path / "codex-rejected-cas.pem"
    if present:
        pem.touch()
    assert runpy.run_path(str(hook))["datas"] == ([(str(pem), ".")] if present else [])
