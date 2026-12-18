"""command.dispatch reports a listed skill that fails to load as a load failure.

The skill stage used to swallow every failure and return "no match", so a skill that the
command map lists (and the picker offers) but whose body cannot be loaded ended in
``not a quick/plugin/bundle/skill command: <name>``: a claim that the command does not exist.
"""

import json

import pytest

from tui_gateway import server

NOT_A_COMMAND = "not a quick/plugin/bundle/skill command"


@pytest.fixture
def ghost_skill(tmp_path, monkeypatch):
    """A real, listed skill on disk in a temp HERMES_HOME."""
    from agent import skill_commands
    from tools import skills_tool

    home = tmp_path / ".hermes"
    skills_dir = home / "skills"
    skill_dir = skills_dir / "ghost"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: ghost\ndescription: Listed skill.\n---\n\nGhost body.\n", encoding="utf-8")
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(skills_tool, "SKILLS_DIR", skills_dir)
    monkeypatch.setattr(skill_commands, "_skill_commands_by_key", {})
    assert "/ghost" in skill_commands.get_interactive_skill_commands()
    return skill_dir


def _dispatch(name, arg=""):
    sid = "unloadable-skill"
    server._sessions[sid] = {"session_key": sid, "agent": None}
    try:
        return server.handle_request({"id": "d", "method": "command.dispatch",
                                      "params": {"session_id": sid, "name": name, "arg": arg}})
    finally:
        server._sessions.pop(sid, None)


def test_listed_skill_whose_body_fails_to_load_is_reported_as_a_load_failure(ghost_skill, monkeypatch):
    from tools import skills_tool

    def refuse(*_a, **_k):
        return json.dumps({"success": False, "error": "SKILL.md could not be read"})

    monkeypatch.setattr(skills_tool, "skill_view", refuse)

    error = _dispatch("ghost").get("error") or {}

    assert error.get("code") == 4018, error
    assert NOT_A_COMMAND not in error["message"], error
    assert "/ghost is listed but could not be loaded" in error["message"], error
    assert str(ghost_skill) in error["message"], error


def test_load_exception_reaches_the_client(ghost_skill, monkeypatch):
    from agent import skill_commands

    def boom(*_a, **_k):
        raise OSError("Input/output error")

    monkeypatch.setattr(skill_commands, "_render_skill_block", boom)

    error = _dispatch("ghost", "do the thing").get("error") or {}

    assert NOT_A_COMMAND not in error.get("message", ""), error
    assert "OSError: Input/output error" in error["message"], error


def test_unlisted_name_keeps_the_routing_refusal(ghost_skill):
    error = _dispatch("definitely-not-a-command").get("error") or {}

    assert NOT_A_COMMAND in error.get("message", ""), error
