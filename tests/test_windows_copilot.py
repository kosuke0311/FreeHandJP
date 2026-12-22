"""Offline checks for the fork's bundled adapter, account selection and Windows Credential Manager."""
from __future__ import annotations

import asyncio
import io
import json
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace as NS

import pytest

from freehand import copilot_bridge, server, session
from freehand.runtime import copilot, providers, pylaunch
from freehand.runtime.agent import Agent
from freehand.windows.accounts import AccountSelection
from fakes import make_session, transcript
from test_copilot import Wire, fake_process


@pytest.fixture(autouse=True)
def fake_sdk(monkeypatch):
    monkeypatch.setattr(copilot, "available", lambda: True)
    monkeypatch.setattr(copilot, "FILE_SIGN_IN", False)


@pytest.mark.parametrize("override", [None, "adapter-python"])
def test_frozen_adapter_launches_the_bundled_entry_or_explicit_python(monkeypatch, override):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("PYTHONPATH", ".")
    monkeypatch.delenv("FREEHAND_COPILOT_PYTHON", raising=False)
    if override:
        monkeypatch.setenv("FREEHAND_COPILOT_PYTHON", override)
    commands = []

    def capture(args, **kwargs):
        commands.append(args)
        assert "PYTHONPATH" not in kwargs["env"]
        assert kwargs["env"]["PYTHONUNBUFFERED"] == "1"
        if sys.platform == "win32":
            assert kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW
            assert not kwargs["creationflags"] & subprocess.CREATE_NEW_CONSOLE
        else:
            assert kwargs["start_new_session"]
        raise OSError("test launch")

    monkeypatch.setattr(subprocess, "Popen", capture)
    with pytest.raises(copilot.CopilotError, match="Could not start"):
        copilot.Bridge().start()
    expected = (pylaunch.module_command("freehand.copilot_bridge", python=override)
                if override else [sys.executable, "__copilot__"])
    assert commands == [expected]


def test_adapter_returns_only_the_chosen_account_to_the_login_child(monkeypatch):
    fake_process(monkeypatch, 'import json,sys\nassert json.loads(input())["operation"] == "login"\n'
                 'print(json.dumps({"accounts": [{"accountId": "choice"}]}), flush=True)\n'
                 'reply=json.loads(input())\nprint(json.dumps({"result":reply}), flush=True)')
    bridge = copilot.Bridge()
    try:
        result = bridge.request("login", notify=lambda m: m["accounts"][0]["accountId"], timeout=5)
        assert result == {"accountId": "choice"}
    finally:
        bridge.close()


@pytest.mark.parametrize("ending", ["completed", "needs-account-selection", "needs-plaintext-consent", "error"])
def test_sdk_device_login_never_approves_extra_storage_or_account_decisions(ending, monkeypatch):
    async def run():
        calls, emitted = [], []
        def step(data):
            return NS(to_dict=lambda: data)
        async def begin(request):
            calls.append(("begin", request.kind, request.method))
            return NS(flow_id="flow", step=step({"kind": "device-code", "verificationUri":
                      "https://github.com/login/device", "userCode": "TEST-CODE"}))
        async def advance(request):
            calls.append(("advance", request.flow_id))
            if ending == "needs-account-selection":
                if getattr(request, "input", None) is None:
                    return step({"kind": "completed", "result": {"status": ending, "accounts": [
                        {"accountId": "opaque-id", "login": "octocat", "host": "github.com", "kind": "github"}]}})
                assert request.input == "opaque-id"
                return step({"kind": "completed", "result": {"status": "completed"}})
            return step({"kind": "error" if ending == "error" else "completed", "result": {"status": ending}})
        async def cancel(request):
            calls.append(("cancel", request.flow_id))
        async def create(**kwargs):
            assert kwargs["execution"]["max_tool_turns"] == 0
            assert kwargs["tools"]["available_tools"] == []
            return NS(session_id="login-session", rpc=NS(accounts=NS(login=NS(begin=begin, advance=advance,
                                                                             cancel=cancel))))
        async def delete(sid):
            calls.append(("delete", sid))
        async def status():
            return NS(is_authenticated=True, login="octocat")
        sdk = NS(AuthLoginBeginRequest=Wire, AuthLoginAdvanceRequest=Wire, AuthLoginCancelRequest=Wire,
                 LoginProviderKind=NS(GIT_HUB="gitHub"), AuthLoginMethod=NS(DEVICE_CODE="device-code"))
        client = NS(create_session=create, delete_session=delete, get_auth_status=status)
        def make_client(mode, runtime):
            assert mode == "coding-agent"
            return client

        async def stop():
            pass

        client.stop = stop
        runtime = NS(for_inprocess=lambda **kw: None)
        monkeypatch.setitem(sys.modules, "copilot", NS(CopilotClient=make_client, RuntimeConnection=runtime, rpc=sdk))
        monkeypatch.setitem(sys.modules, "copilot.rpc", sdk)
        monkeypatch.setitem(sys.modules, "copilot._generated.rpc", NS(_InternalServerRpc=None))
        request = json.dumps({"operation": "login", "allow_plaintext": True}) + "\n"
        if ending == "needs-account-selection":
            request += json.dumps({"accountId": "opaque-id"}) + "\n"
        monkeypatch.setattr(sys, "stdin", io.StringIO(request))
        await copilot_bridge.serve(emitted.append)
        assert emitted.pop(0) == {"login": {"url": "https://github.com/login/device", "code": "TEST-CODE"}}
        if ending == "needs-account-selection":
            account = {"accountId": "opaque-id", "login": "octocat", "host": "github.com"}
            assert emitted.pop(0) == {"accounts": [account]}
        if ending in ("completed", "needs-account-selection"):
            assert emitted == [{"result": {"authenticated": True, "login": "octocat"}}]
        else:
            error_message = "plaintext" if ending == "needs-plaintext-consent" else "expired"
            assert len(emitted) == 1 and error_message in emitted[0]["error"]
        advances = [("advance", "flow")] * (2 if ending == "needs-account-selection" else 1)
        cancelled = [] if ending in ("completed", "needs-account-selection") else [("cancel", "flow")]
        assert calls == [("begin", "gitHub", "device-code"), *advances, *cancelled, ("delete", "login-session")]
    asyncio.run(run())


def test_native_sign_in_skips_file_consent_and_reuses_a_pending_selection(tmp_path, monkeypatch):
    hub = server.Hub(tmp_path)
    finished = threading.Event()

    def invoke(operation, *, notify, timeout, data):
        assert operation == "login" and timeout > 10 * 60 and data == {"allow_plaintext": False}
        try:
            selected = notify({"accounts": [{"accountId": "one"}, {"accountId": "two"}]})
            return {"authenticated": selected == "two"}
        finally:
            finished.set()

    monkeypatch.setattr(copilot, "invoke", invoke)
    first = hub.sign_in_copilot()
    try:
        pending = first["selection"]
        assert hub.sign_in_copilot(True)["selection"] == pending
        assert not hub.copilot_selection.answer("old", "two")
        assert not hub.copilot_selection.answer(pending["id"], "other")
        assert hub.copilot_selection.answer(pending["id"], "two")
        assert not hub.copilot_selection.answer(pending["id"], "two")
        assert finished.wait(5)
    finally:
        hub.copilot_selection.close()
        hub.workbench.close()
        hub.html_previews.close()


def test_timed_out_selection_cannot_accept_an_answer():
    state = {}
    selection = AccountSelection(state, threading.Event(), 0)
    with pytest.raises(copilot.CopilotError, match="timed out"):
        selection.ask([{"accountId": "one"}])
    assert "selection" not in state


def test_replacing_a_sign_in_releases_the_waiter_and_refuses_late_answers():
    state, ready = {}, threading.Event()
    selection = AccountSelection(state, ready, 5)
    with ThreadPoolExecutor(max_workers=1) as pool:
        answer = pool.submit(selection.ask, [{"accountId": "one"}])
        assert ready.wait(2)
        pending = state["selection"]
        selection.close()
        with pytest.raises(copilot.CopilotError, match="replaced"):
            answer.result(timeout=2)
        assert "selection" not in state
        assert not selection.answer(pending["id"], "one")
        with pytest.raises(copilot.CopilotError, match="replaced"):
            selection.ask([{"accountId": "one"}])


def test_auto_uses_sdk_limits_even_with_an_old_picker_output_cap(monkeypatch):
    monkeypatch.setattr(session, "context_window", lambda slug: 32000)
    config = {"provider": providers.COPILOT, "model_options": {"auto": {"max_output_tokens": 256}}}
    changes = session.model_changes(config, "auto")
    assert changes["context_window"] is None
    assert changes["max_output_tokens"] is None


def test_saved_copilot_model_limit_allows_new_and_existing_conversations(monkeypatch, tmp_path):
    model = "gpt-6.2-sol"
    options = {model: {"context_window": 400000, "max_output_tokens": 128000}}
    session.write_settings({"provider": "copilot", "model": model, "model_options": options})
    config = session.new_config(tmp_path, interactive=True)
    assert config["context_window"] == 400000
    assert not config.get("max_output_tokens")

    class Bridge:
        def request(self, operation, data, **kwargs):
            assert operation == "call" and data["model"] == model
            assert "max_output_tokens" not in data and "てすと" in json.dumps(data["items"], ensure_ascii=False)
            return {"output": {"role": "assistant", "content": "受信しました"}, "status": "completed"}

        def close(self):
            pass

    monkeypatch.setattr(copilot, "Bridge", Bridge)
    h = make_session(tmp_path, providers.Copilot.api_base, provider="copilot", model=model)
    path = h / "config.json"
    existing = {**json.loads(path.read_text()), **config, "max_output_tokens": 128000}
    path.write_text(json.dumps(existing), encoding="utf-8")
    (h / "task.md").write_text("てすと", encoding="utf-8")
    assert Agent(h).run() == 0
    assert any(item.get("content") == "受信しました" for item in transcript(h))


@pytest.mark.parametrize("defaults, expected", [({}, None), ({"max_output_tokens": 256}, 256), (None, 256)])
def test_copilot_only_discards_a_limit_inherited_from_the_old_picker(defaults, expected):
    cfg = {"model": "example", "max_output_tokens": 256, "model_defaults": defaults,
           "model_options": {"example": {"max_output_tokens": 256}}}
    copilot.restore_output_limit(cfg)
    assert cfg["max_output_tokens"] == expected
