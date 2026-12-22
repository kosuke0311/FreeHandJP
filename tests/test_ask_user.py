"""Interactive questions use a tool result, independent of steering, commands and queued messages."""
import json

import pytest

from fake_providers import FakeAnthropic, FakeChat, text, tool_use
from fakes import FakeResponses, call, say, transcript
from freehand import control, export, session
from repl_driver import Driver, wait_until
from test_progress_updates import agent


@pytest.mark.parametrize("provider", ["openai-responses", "openai-chat", "anthropic"])
def test_question_is_optional_and_returns_one_answer(tmp_path, provider):
    args = {"question": "Which format?", "options": ["CSV", "JSON"]}
    script = {"openai-responses": [[call("ask_user", 1, **args)], [say("Done")]],
              "openai-chat": [{"tool_calls": [("ask_user", args)]}, {"content": "Done"}],
              "anthropic": [[tool_use("ask_user", 1, **args)], [text("Done")]]}[provider]
    srv = {"openai-responses": FakeResponses, "openai-chat": FakeChat, "anthropic": FakeAnthropic}[provider](script)
    try:
        a = agent(tmp_path, srv, provider)
        assert [tool["name"] for tool in a.tools] == ["bash"]
        a.questions_enabled = True
        assert [tool["name"] for tool in a.tools] == ["bash", "ask_user"]
        a._interactive = False
        assert [tool["name"] for tool in a.tools] == ["bash"]
        accepted = []

        def observe(kind, data):
            if kind == "question":
                ident = data["question"]["id"]
                for key, answer in (("old", "CSV"), (ident, " "), (ident, "XML"), (ident, "JSON")):
                    accepted.append(a.answer_question(key, answer))

        a.observer = observe
        assert a.submit("convert") == ("replied", "Done")
        assert accepted == [False, False, True, False] and a.question is None
        spec = srv.requests[0]["tools"][1]
        assert spec.get("function", spec)["name"] == "ask_user"
        assert "XML" in json.dumps(srv.requests[1])
    finally:
        srv.close()


def test_malformed_questions_do_not_wait(tmp_path):
    srv = FakeResponses([[call("ask_user", 1, question=" "), call("ask_user", 2, question="Which?", options=[5])],
                         [say("Done")]])
    try:
        a = agent(tmp_path, srv)
        a.questions_enabled = True
        a.observer = lambda kind, data: a.cancel() if kind == "question" else None
        assert a.submit("go") == ("replied", "Done")
        results = [i["output"] for i in transcript(a.h) if i.get("type") == "function_call_output"]
        assert "question must" in results[0] and "options must" in results[1]
    finally:
        srv.close()


def test_terminal_choices_free_text_and_cancel(tmp_path):
    srv = FakeResponses([[call("ask_user", 1, question="Format?", options=["CSV", "JSON"]),
                          call("ask_user", 2, question="Name?", options=["data"])],
                         [say("Done")], [call("ask_user", 3, question="Next?")]])
    try:
        session.save_setting("api_base", srv.url)
        d = session.create(tmp_path, interactive=True)
        drv = Driver(d, tmp_path)
        drv.send("convert\r")
        wait_until(lambda: drv.app.asking == "Choose an answer", what="the options")
        drv.send("\x1b[B\r")
        wait_until(lambda: drv.app.agent.question and drv.app.agent.question["question"] == "Name?"
                   and drv.app.asking == "Choose an answer")
        drv.send("\x1b[B\r")
        wait_until(lambda: drv.app.asking == "Your answer")
        drv.send("\r/quit <sample>\r")  # empty Enter keeps the answer field open
        drv.wait_idle()
        results = [i["output"] for i in srv.requests[1]["input"] if i.get("type") == "function_call_output"]
        assert results == ["JSON", "/quit <sample>"]
        assert [e["answer"] for e in control.history(d) if e["type"] == "answer"] == results
        assert "/quit &lt;sample&gt;" in export.export_html(d)
        assert "/quit <sample>" in session.export_markdown(d)
        drv.send("continue\r")
        wait_until(lambda: drv.app.asking == "Your answer")
        drv.send("\x1b")
        drv.wait_idle()
        assert drv.app.agent.question is None and len(srv.requests) == 3
        assert not drv.app.agent.provider.open_calls(drv.app.agent.items)
        drv.quit()
    finally:
        srv.close()
