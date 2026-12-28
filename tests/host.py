# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Offline fixtures for CLI plans that complete on the first submission."""
from unittest.mock import Mock

from cli import pw


def action_host(**capabilities):
    capabilities.setdefault("guard_aim", True)
    return dict(status="ok", target="t", capabilities=capabilities,
                actions=[dict(name="IA_MouseLook", handle="look"), dict(name="IA_Move", handle="move")])


def single_submission(state, args, *, expected="batch"):
    call = Mock(side_effect=[state, dict(status="completed", rows=[])])
    pw.execute(call, args)
    operations = [request.args[0] for request in call.call_args_list]
    if operations != ["describe", "submit"] or call.call_args.kwargs.get("test") != expected:
        raise AssertionError(f"Expected describe then one {expected} submission, got {call.call_args_list}")
    return call.call_args.kwargs
