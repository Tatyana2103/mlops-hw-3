"""Тесты валидации инструментов и доступа."""
from nimbus.agent.tools import validate_tool_call, execute_tool, ToolContext


def test_unknown_tool_rejected():
    ok, err = validate_tool_call("drop_table", {})
    assert not ok and "unknown tool" in err


def test_invalid_service_rejected():
    ok, err = validate_tool_call("get_service_status", {"service_id": "billing"})
    assert not ok and "unknown service_id" in err


def test_get_ticket_forbidden():
    ctx = ToolContext(user_id="alice", tenant_id="aurora", role="user")
    res = execute_tool("get_ticket", {"ticket_id": "T200"}, ctx)
    assert not res.ok and "forbidden" in res.error