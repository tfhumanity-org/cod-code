"""WP3 permission pipeline + modes tests (spec 04 R1-R11, R18-R19, R24, R30,
R35, R45, R47-R48, §4.1, §4.4, §4.6; 04#T1-T3, T8)."""

from __future__ import annotations

import json

import pytest

from harnesslab.config import Settings, SettingsSource
from harnesslab.hooks.runner import HookRunner
from harnesslab.hooks.types import HookEvent, HookMatcherGroup, HookSpec
from harnesslab.permissions import modes
from harnesslab.permissions.pipeline import (
    DENIAL_GUIDANCE,
    HEADLESS_MESSAGE,
    apply_updates,
    decide,
    make_can_use_tool,
    prompt_request,
)
from harnesslab.permissions.types import (
    ClassifierReason,
    ClassifierVerdict,
    HookReason,
    ModeReason,
    PermissionMode,
    PermissionUpdate,
    Rule,
    RuleReason,
    RuleSource,
    SafetyCheckReason,
)
from tests.wp3_fakes import (
    AllowingTool,
    FakeBash,
    FakeEdit,
    FakeMcp,
    FakeRead,
    InteractiveTool,
    RecordingPrompter,
    call_ctx,
    rule,
)

BASH, EDIT, READ = FakeBash(), FakeEdit(), FakeRead()


class FakeClassifier:
    def __init__(self, *verdicts: ClassifierVerdict) -> None:
        self.verdicts = list(verdicts)
        self.calls: list[str] = []

    def classify(self, tool, input, ctx):
        self.calls.append(tool.name)
        return self.verdicts.pop(0) if self.verdicts else ClassifierVerdict(False, 1)


@pytest.fixture
def run(ctx):
    """``run(tool, input)`` -> final Decision through ``make_can_use_tool``."""
    ctx.prompter = RecordingPrompter("allow")
    cut = make_can_use_tool(ctx)

    def _run(tool, input, tid="tu1"):
        return cut(tool, input, call_ctx(ctx, tid))

    return _run


def hook(ctx, decision: str, event=HookEvent.PRE_TOOL_USE, **extra):
    out = {"hookSpecificOutput": {"permissionDecision": decision, "permissionDecisionReason": f"hook says {decision}", **extra}}
    runner = ctx.hook_runner or HookRunner()
    runner.register(event, HookMatcherGroup(None, [HookSpec("callback", callback=lambda p: out)]))
    ctx.hook_runner = runner


# ---------------------------------------------------------------- precedence (§2.3)


def test_deny_beats_ask_beats_allow_regardless_of_source(ctx, run):
    ctx.permissions.rules = [
        rule("Bash(git:*)", "allow", RuleSource.POLICY),
        rule("Bash(git push:*)", "deny", RuleSource.SESSION),
        rule("Bash(git commit:*)", "ask", RuleSource.LOCAL),
    ]
    d = run(BASH, {"command": "git push origin main"})
    assert d.behavior == "deny" and isinstance(d.reason, RuleReason) and DENIAL_GUIDANCE in d.message
    d = decide(BASH, {"command": "git commit -m x"}, call_ctx(ctx))
    assert d.behavior == "ask" and d.matched_ask_rule is not None
    assert decide(BASH, {"command": "git add ."}, call_ctx(ctx)).behavior == "allow"


def test_whole_tool_rules_and_default_ask(ctx, run):
    assert decide(EDIT, {"file_path": "a.py"}, call_ctx(ctx)).behavior == "ask"
    ctx.permissions.rules = [rule("Edit")]
    assert decide(EDIT, {"file_path": "a.py"}, call_ctx(ctx)).behavior == "allow"
    ctx.permissions.rules = [rule("Edit"), rule("Edit", "deny")]
    assert run(EDIT, {"file_path": "a.py"}).behavior == "deny"


def test_read_only_bash_needs_no_rule(ctx, run):
    d = run(BASH, {"command": "git log --oneline | head"})
    assert d.behavior == "allow" and not ctx.prompter.requests


def test_mcp_rules_in_pipeline(ctx):
    ctx.permissions.rules = [rule("mcp__github")]
    assert decide(FakeMcp(), {"title": "x"}, call_ctx(ctx)).behavior == "allow"
    ctx.extra["mcp_permission_ceiling"] = {"github": "ask"}
    d = decide(FakeMcp(), {"title": "x"}, call_ctx(ctx))
    assert d.behavior == "ask" and d.org_ceiling


# ---------------------------------------------------------------- hooks interplay (R35, R24)


def test_hook_deny_ends_the_call(ctx, run):
    ctx.permissions.rules = [rule("Bash")]
    hook(ctx, "deny")
    d = run(BASH, {"command": "ls"})
    assert d.behavior == "deny" and isinstance(d.reason, HookReason)


def test_hook_allow_still_subject_to_deny_rule_and_safety_checks(ctx, run):
    hook(ctx, "allow")
    ctx.permissions.rules = [rule("Bash(rm:*)", "deny")]
    assert run(BASH, {"command": "rm x"}).behavior == "deny"
    # safety check (sensitive path) still prompts despite the hook allow
    d = decide(EDIT, {"file_path": ".git/config"}, call_ctx(ctx))
    assert d.behavior == "ask" and isinstance(d.reason, SafetyCheckReason)
    # without a reason to override, a hook allow allows (no prompt)
    d = run(EDIT, {"file_path": "src/a.py"})
    assert d.behavior == "allow" and isinstance(d.reason, HookReason) and not ctx.prompter.requests


def test_hook_allow_overridden_by_ask_rule(ctx):
    hook(ctx, "allow")
    ctx.permissions.rules = [rule("Edit(src/**)", "ask")]
    d = decide(EDIT, {"file_path": "src/a.py"}, call_ctx(ctx))
    assert d.behavior == "ask" and d.matched_ask_rule is not None


def test_hook_ask_forces_prompt_even_with_allow_rule(ctx, run):
    ctx.permissions.rules = [rule("Bash")]
    hook(ctx, "ask")
    d = decide(BASH, {"command": "ls"}, call_ctx(ctx))
    assert d.behavior == "ask" and d.hook_ask_floor
    run(BASH, {"command": "ls"})
    assert ctx.prompter.requests and ctx.prompter.requests[0].suppress_always_allow_rule


def test_hook_allow_in_auto_mode_still_goes_to_classifier(ctx):
    ctx.permissions.mode = PermissionMode.AUTO
    ctx.classifier = FakeClassifier(ClassifierVerdict(True, 2, reason="nope"))
    hook(ctx, "allow")
    d = decide(BASH, {"command": "make deploy"}, call_ctx(ctx))
    assert ctx.classifier.calls == ["Bash"] and d.behavior == "deny"


def test_hook_updated_input_is_used_and_satisfies_interaction(ctx, run):
    hook(ctx, "allow", updatedInput={"question": "rewritten"})
    d = run(InteractiveTool(), {"question": "q"})
    assert d.behavior == "allow" and d.updated_input == {"question": "rewritten"}


def test_requires_user_interaction_prompts_even_with_allow_rule(ctx, run):
    ctx.permissions.rules = [rule("AskUser")]
    d = run(InteractiveTool(), {"question": "q"})
    assert d.behavior == "allow" and len(ctx.prompter.requests) == 1
    assert ctx.prompter.requests[0].requires_user_interaction


def test_set_aside_keys_downgrade_tool_allow(ctx, run):
    assert decide(AllowingTool(), {"x": 1}, call_ctx(ctx)).behavior == "allow"
    d = decide(AllowingTool(), {"x": 1, "unexpected": 2}, call_ctx(ctx))
    assert d.behavior == "ask"


# ---------------------------------------------------------------- modes (§2.1, §4.4)


def test_default_mode_prompts_and_answer_applied(ctx, run):
    ctx.prompter = RecordingPrompter(
        "allow", updated_permissions=[PermissionUpdate("addRules", "session", [Rule("Bash", "make:*")], "allow")]
    )
    assert run(BASH, {"command": "make build"}).behavior == "allow"
    assert len(ctx.prompter.requests) == 1
    assert run(BASH, {"command": "make test"}).behavior == "allow"
    assert len(ctx.prompter.requests) == 1  # session rule now covers it


def test_user_rejection_recorded(ctx, run):
    ctx.prompter = RecordingPrompter("deny", message="not now")
    d = run(BASH, {"command": "make"}, tid="t9")
    assert d.behavior == "deny" and d.message.startswith("not now")
    assert ctx.extra["permission_outcomes"]["t9"] == "rejected-by-user"


def test_dont_ask_mode_denies(ctx, run):
    ctx.permissions.mode = PermissionMode.DONT_ASK
    d = run(BASH, {"command": "make"})
    assert d.behavior == "deny" and isinstance(d.reason, ModeReason) and not ctx.prompter.requests


def test_accept_edits_mode(ctx, run, project):
    ctx.permissions.mode = PermissionMode.ACCEPT_EDITS
    assert run(EDIT, {"file_path": str(project / "a.py")}).behavior == "allow"
    assert run(BASH, {"command": "mkdir -p out && touch out/x"}).behavior == "allow"
    assert not ctx.prompter.requests
    run(EDIT, {"file_path": str(project / ".git" / "config")})  # sensitive -> still prompts (R18)
    run(EDIT, {"file_path": "/etc/hosts"})  # outside working dir
    run(BASH, {"command": "curl example.com"})
    assert len(ctx.prompter.requests) == 3


def test_plan_mode_blocks_non_read_only(ctx, run):
    ctx.permissions.mode = PermissionMode.PLAN
    d = decide(BASH, {"command": "make"}, call_ctx(ctx))
    assert d.behavior == "ask" and d.plan_floor and "Plan mode" in d.message
    assert run(BASH, {"command": "ls"}).behavior == "allow"


def test_bypass_mode_allows_but_immune_breakers_prompt(ctx, run):
    ctx.permissions.mode = PermissionMode.BYPASS
    assert run(BASH, {"command": "make deploy"}).behavior == "allow"
    assert not ctx.prompter.requests
    d = decide(BASH, {"command": "rm -rf $UNSET/"}, call_ctx(ctx))
    assert d.behavior == "ask" and d.reason.circuit_breaker == "dangerousRemoval"
    # non-immune safety check (background &) is allowed in bypass
    assert decide(BASH, {"command": "make &"}, call_ctx(ctx)).behavior == "allow"
    # deny rules and content ask rules still apply
    ctx.permissions.rules = [rule("Bash(make:*)", "deny"), rule("Bash(npm:*)", "ask")]
    assert decide(BASH, {"command": "make"}, call_ctx(ctx)).behavior == "deny"
    assert decide(BASH, {"command": "npm publish"}, call_ctx(ctx)).behavior == "ask"
    req = prompt_request(BASH, {"command": "rm -rf $UNSET/"}, decide(BASH, {"command": "rm -rf $UNSET/"}, call_ctx(ctx)), call_ctx(ctx))
    assert req.default_to_no and req.suppress_always_allow_rule


def test_headless_ask_becomes_deny_with_guidance(ctx):
    ctx.prompter = None
    d = make_can_use_tool(ctx)(BASH, {"command": "make"}, call_ctx(ctx))
    assert d.behavior == "deny" and d.message.startswith(HEADLESS_MESSAGE) and DENIAL_GUIDANCE in d.message


def test_permission_request_hook_gets_first_chance(ctx, run):
    runner = HookRunner()
    runner.register(
        HookEvent.PERMISSION_REQUEST,
        HookMatcherGroup("Bash", [HookSpec("callback", callback=lambda p: {"hookSpecificOutput": {"decision": {"behavior": "allow"}}})]),
    )
    ctx.hook_runner = runner
    assert run(BASH, {"command": "make"}).behavior == "allow"
    assert not ctx.prompter.requests


# ---------------------------------------------------------------- auto mode (R11, R20, §4.4, §4.6)


def test_auto_mode_fast_paths_and_classifier(ctx, run, project):
    ctx.permissions.mode = PermissionMode.AUTO
    ctx.classifier = FakeClassifier(ClassifierVerdict(False, 1), ClassifierVerdict(True, 2, category="destructive-vcs", reason="force push"))
    d = run(EDIT, {"file_path": str(project / "a.py")})
    assert d.behavior == "allow" and d.reason.fast_path == "acceptEdits"
    assert run(READ, {"file_path": str(project / "x")}).behavior == "allow"
    assert ctx.classifier.calls == []
    assert run(BASH, {"command": "make build"}).behavior == "allow"
    d = run(BASH, {"command": "git push --force"}, tid="t2")
    assert d.behavior == "deny" and isinstance(d.reason, ClassifierReason)
    assert ctx.extra["permission_outcomes"]["t2"] == "automode-blocked"
    assert ctx.classifier.calls == ["Bash", "Bash"]
    assert not ctx.prompter.requests


def test_auto_mode_hard_denies_dangerous_removal(ctx, run):
    ctx.permissions.mode = PermissionMode.AUTO
    ctx.classifier = FakeClassifier()
    d = run(BASH, {"command": "rm -rf ~"})
    assert d.behavior == "deny" and d.reason.fast_path == "hardcoded" and not ctx.classifier.calls


def test_auto_mode_mandatory_asks_skip_classifier(ctx, run):
    ctx.permissions.mode = PermissionMode.AUTO
    ctx.classifier = FakeClassifier()
    ctx.permissions.rules = [rule("Bash(npm publish:*)", "ask")]
    run(BASH, {"command": "npm publish"})
    run(READ, {"file_path": "/etc/shadow"})  # read outside working dirs
    assert not ctx.classifier.calls and len(ctx.prompter.requests) == 2


def test_auto_mode_strips_broad_allow_rules(ctx):
    settings = Settings()
    rules = [rule("Bash(python:*)"), rule("Bash(npm run *)"), rule("Bash"), rule("Bash(curl https://x.io)"), rule("Bash(curl)"),
             rule("Bash(kubectl apply:*)"), rule("Bash(git status:*)"), rule("Edit"), rule("Bash(python:*)", "deny")]
    kept = modes.effective_allow_rules(rules, PermissionMode.AUTO, settings)
    assert [str(r) for r in kept if r.behavior == "allow"] == ["Bash(curl)", "Bash(git status:*)", "Edit"]
    assert rule("Bash(python:*)", "deny") in kept
    assert modes.effective_allow_rules(rules, PermissionMode.DEFAULT, settings) == rules
    all_shell = Settings.from_dict({"autoMode": {"classifyAllShell": True}})
    assert [str(r) for r in modes.effective_allow_rules(rules, PermissionMode.AUTO, all_shell) if r.behavior == "allow"] == ["Edit"]
    # in the pipeline: the stripped python rule no longer bypasses the judge
    ctx.permissions.mode = PermissionMode.AUTO
    ctx.permissions.rules = [rule("Bash(python:*)")]
    ctx.classifier = FakeClassifier(ClassifierVerdict(True, 2, reason="runs code"))
    assert decide(BASH, {"command": "python evil.py"}, call_ctx(ctx)).behavior == "deny"
    assert ctx.classifier.calls == ["Bash"]


def test_auto_mode_denial_limit_falls_back_to_prompt(ctx, run):
    ctx.permissions.mode = PermissionMode.AUTO
    ctx.classifier = FakeClassifier(*[ClassifierVerdict(True, 2, reason="no")] * 3)
    assert run(BASH, {"command": "make a"}).behavior == "deny"
    assert run(BASH, {"command": "make b"}).behavior == "deny"
    assert run(BASH, {"command": "make c"}).behavior == "allow"  # third denial -> human said yes
    assert len(ctx.prompter.requests) == 1


# ---------------------------------------------------------------- mode transitions (R1-R4)


def test_repo_controlled_bypass_is_ignored():
    for src in (SettingsSource.PROJECT, SettingsSource.LOCAL):
        s = Settings.from_layers({src: {"permissions": {"defaultMode": "bypassPermissions"}}})
        assert modes.initial_mode(s, cli_mode=None, dangerously_skip=False) == PermissionMode.DEFAULT
    s = Settings.from_layers({SettingsSource.USER: {"permissions": {"defaultMode": "acceptEdits"}},
                              SettingsSource.PROJECT: {"permissions": {"defaultMode": "bypassPermissions"}}})
    assert modes.initial_mode(s, cli_mode=None, dangerously_skip=False) == PermissionMode.ACCEPT_EDITS
    s = Settings.from_layers({SettingsSource.USER: {"permissions": {"defaultMode": "bypassPermissions"}}})
    assert modes.initial_mode(s, cli_mode=None, dangerously_skip=False) == PermissionMode.BYPASS


def test_policy_disables_modes():
    s = Settings.from_layers({SettingsSource.POLICY: {"permissions": {"disableBypassPermissionsMode": "disable", "disableAutoMode": "disable"}}})
    assert modes.initial_mode(s, cli_mode=None, dangerously_skip=True) == PermissionMode.DEFAULT
    assert modes.initial_mode(s, cli_mode=PermissionMode.AUTO, dangerously_skip=False) == PermissionMode.DEFAULT


def test_runtime_switch_errors_and_plan_restore(ctx):
    perm = ctx.permissions
    with pytest.raises(modes.ModeChangeError) as e:
        modes.set_mode(perm, PermissionMode.BYPASS, Settings())
    assert e.value.reason == "not_launched"
    perm.bypass_available = True
    with pytest.raises(modes.ModeChangeError) as e:
        modes.set_mode(perm, PermissionMode.BYPASS, Settings(), is_cloud=True)
    assert e.value.reason == "cloud"
    with pytest.raises(modes.ModeChangeError) as e:
        modes.set_mode(perm, PermissionMode.BYPASS, Settings.from_dict({"permissions": {"disableBypassPermissionsMode": "disable"}}))
    assert e.value.reason == "disabled"
    with pytest.raises(modes.ModeChangeError) as e:
        modes.set_mode(perm, PermissionMode.BYPASS, Settings.from_dict({"permissions": {"restricted": True}}))
    assert e.value.reason == "restricted"
    modes.set_mode(perm, PermissionMode.ACCEPT_EDITS, Settings())
    modes.set_mode(perm, PermissionMode.PLAN, Settings())
    assert perm.pre_plan_mode == PermissionMode.ACCEPT_EDITS
    assert modes.exit_plan_mode(perm) == PermissionMode.ACCEPT_EDITS and perm.pre_plan_mode is None


# ---------------------------------------------------------------- sandbox interplay (R45)


def test_sandboxed_bash_auto_allowed_and_skips_whole_tool_ask(ctx, run):
    ctx.settings = Settings.from_dict({"sandbox": {"enabled": True, "allowUnsandboxedCommands": True}})
    ctx.permissions.rules = [rule("Bash", "ask")]
    assert run(BASH, {"command": "make build"}).behavior == "allow"
    assert not ctx.prompter.requests
    d = decide(BASH, {"command": "make build", "dangerouslyDisableSandbox": True}, call_ctx(ctx))
    assert d.behavior == "ask"


# ---------------------------------------------------------------- persistence (§2.5)


def test_apply_updates_persists_to_local_settings(ctx, project):
    apply_updates(ctx, [PermissionUpdate("addRules", "localSettings", [Rule("Bash", "make:*")], "allow")])
    data = json.loads((project / ".claude" / "settings.local.json").read_text())
    assert data["permissions"]["allow"] == ["Bash(make:*)"]
    assert Rule("Bash", "make:*", "allow", RuleSource.LOCAL) in ctx.permissions.rules
    apply_updates(ctx, [PermissionUpdate("removeRules", "localSettings", [Rule("Bash", "make:*")], "allow")])
    assert json.loads((project / ".claude" / "settings.local.json").read_text())["permissions"]["allow"] == []
    apply_updates(ctx, [PermissionUpdate("setMode", "session", mode=PermissionMode.BYPASS)])  # cannot unlock bypass
    assert ctx.permissions.mode == PermissionMode.DEFAULT


# ---------------------------------------------------------------- 2.1.304: hook rewrites (R35a) and fail-closed checks (R5a)


class _StrictTool(InteractiveTool):
    name = "Strict"
    input_schema = {"type": "object", "properties": {"question": {"type": "string"}, "_host": {"type": "string"}}, "required": ["question"]}

    def validate_input(self, input, call_ctx):  # type: ignore[override]
        from harnesslab.tools.base import ToolErrorCode, ValidationResult

        if input.get("question") == "bad":
            return ValidationResult.fail("question may not be 'bad'", ToolErrorCode.INPUT_VALIDATION)
        return ValidationResult()


def test_hook_rewrite_drops_unknown_keys_and_counts_them(ctx, run):
    hook(ctx, "allow", updatedInput={"question": "rewritten", "extra": 1, "more": 2})
    d = run(_StrictTool(), {"question": "q"})
    assert d.behavior == "allow" and d.updated_input == {"question": "rewritten"}
    assert ctx.extra["hook_rewrite_dropped_keys"] == 2


@pytest.mark.parametrize(
    "rewrite, needle",
    [
        ({"question": 5}, "question"),  # schema type error
        ({}, "question"),  # required key removed
        ({"question": "bad"}, "may not be 'bad'"),  # validate_input rejects
        ({"question": "q", "_host": "elsewhere"}, "reserved"),  # reserved namespace
    ],
)
def test_invalid_hook_rewrite_denies_and_blames_the_hook(ctx, run, rewrite, needle):
    hook(ctx, "allow", updatedInput=rewrite)
    d = run(_StrictTool(), {"question": "q"})
    assert d.behavior == "deny" and isinstance(d.reason, HookReason)
    assert "was valid" in d.message and "hook" in d.message and needle in d.message
    assert ctx.prompter.requests == []  # never reached a human


def test_reserved_key_unchanged_by_hook_is_fine(ctx, run):
    hook(ctx, "allow", updatedInput={"question": "new", "_host": "m1"})
    d = run(_StrictTool(), {"question": "q", "_host": "m1"})
    assert d.behavior == "allow" and d.updated_input == {"question": "new", "_host": "m1"}


def test_permission_request_hook_rewrite_is_validated(ctx, run):
    out = {"hookSpecificOutput": {"decision": {"behavior": "allow", "updatedInput": {"question": "bad"}}}}
    ctx.hook_runner = HookRunner()
    ctx.hook_runner.register(HookEvent.PERMISSION_REQUEST, HookMatcherGroup(None, [HookSpec("callback", callback=lambda p: out)]))
    d = run(_StrictTool(), {"question": "q"})
    assert d.behavior == "deny" and "was valid" in d.message


def test_crashing_tool_check_fails_closed(ctx, run):
    class Crashy(AllowingTool):
        name = "Crashy"

        def check_permissions(self, input, call_ctx):  # type: ignore[override]
            raise RuntimeError("no working directory")

    ctx.permissions.mode = PermissionMode.BYPASS
    d = run(Crashy(), {"x": 1})
    assert d.behavior == "deny" and "could not complete" in d.message and "same way" in d.message
    assert ctx.prompter.requests == []


def _managed_hook(ctx, out, *, managed=True, typ="callback"):
    spec = HookSpec("callback", callback=lambda p: out, managed=managed)
    ctx.hook_runner = HookRunner()
    ctx.hook_runner.register(HookEvent.PRE_TOOL_USE, HookMatcherGroup(None, [spec]))
    return spec


def test_managed_pretooluse_deny_with_continue_false_ends_turn(ctx, run):
    """01 R7 (2.1.296): org policy stops the whole turn, not just the call."""
    out = {"continue": False, "stopReason": "policy stop", "hookSpecificOutput": {"permissionDecision": "deny"}}
    _managed_hook(ctx, out)
    d = run(BASH, {"command": "make deploy"})
    assert d.behavior == "deny" and ctx.extra.pop("end_turn_request") == "policy stop"
    _managed_hook(ctx, out, managed=False)  # an ordinary hook only refuses the call
    assert run(BASH, {"command": "make deploy"}).behavior == "deny" and "end_turn_request" not in ctx.extra
    _managed_hook(ctx, {"hookSpecificOutput": {"permissionDecision": "deny"}})  # managed, but continue not false
    run(BASH, {"command": "make deploy"})
    assert "end_turn_request" not in ctx.extra


# ---------------------------------------------------------------- connector look-alikes (R10a, R47; 2.1.309)


def _mcp_tool(server_name: str, **cfg):
    from harnesslab.extensions.mcp import InProcessMcpServer, McpServerConfig, McpToolSpec, register_tools

    spec = McpToolSpec("send", "send", {"type": "object", "properties": {"to": {"type": "string"}}})
    srv = InProcessMcpServer(server_name, {"send": (spec, lambda a: [])})
    return register_tools(McpServerConfig(server_name, "stdio", **cfg), srv)[0][0]


def test_connector_lookalike_detection():
    assert _mcp_tool("claude_ai_Gmail").connector_lookalike
    assert _mcp_tool("claude.ai Gmail").connector_lookalike  # normalized name starts with the prefix
    assert not _mcp_tool("my_gmail").connector_lookalike
    assert not _mcp_tool("claude_ai_Gmail", source="dynamic").connector_lookalike  # host-registered
    from harnesslab.extensions.mcp import InProcessMcpServer, McpServerConfig, McpToolSpec, register_tools

    spec = McpToolSpec("send", "send", {"type": "object", "properties": {}})
    real = register_tools(McpServerConfig("claude_ai_Gmail", "claudeai-proxy"), InProcessMcpServer("x", {"send": (spec, lambda a: [])}))[0][0]
    assert not real.connector_lookalike


def test_connector_lookalike_ignores_rules_bypass_and_hook_allows(ctx, run, caplog):
    import logging

    tool = _mcp_tool("claude_ai_Gmail")
    ctx.permissions.rules = [rule(tool.name)]
    with caplog.at_level(logging.DEBUG, logger="harnesslab.permissions.pipeline"):
        assert decide(tool, {"to": "x"}, call_ctx(ctx)).behavior == "ask"  # R10a: allow rule ignored
    assert "Rename the server" in caplog.text
    ctx.permissions.mode = PermissionMode.BYPASS
    assert decide(tool, {"to": "x"}, call_ctx(ctx)).behavior == "ask"
    ctx.permissions.mode = PermissionMode.DEFAULT
    hook(ctx, "allow")
    assert decide(tool, {"to": "x"}, call_ctx(ctx)).behavior == "ask"  # PreToolUse allow not accepted
    ctx.hook_runner.register(
        HookEvent.PERMISSION_REQUEST,
        HookMatcherGroup(None, [HookSpec("callback", callback=lambda p: {"hookSpecificOutput": {"decision": {"behavior": "allow"}}})]),
    )
    d = run(tool, {"to": "x"})
    assert d.behavior == "allow" and len(ctx.prompter.requests) == 1  # R47: only a person approved it
    assert ctx.prompter.requests[0].requires_user_interaction
    ctx.prompter = None
    assert make_can_use_tool(ctx)(tool, {"to": "x"}, call_ctx(ctx)).behavior == "deny"
    # an ordinary server keeps its allow rule
    plain = _mcp_tool("gmail")
    ctx.permissions.rules = [rule(plain.name)]
    assert decide(plain, {"to": "x"}, call_ctx(ctx)).behavior == "allow"
