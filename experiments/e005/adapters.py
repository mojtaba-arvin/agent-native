from __future__ import annotations

import json
from typing import Any

from interface import AgentInterface, PROTOCOL_VERSION, canonical_json


def _dispatch(interface: AgentInterface, request_id: str, tool: str, arguments: dict) -> dict:
    return interface.handle(
        {
            "protocol_version": PROTOCOL_VERSION,
            "request_id": request_id,
            "tool": tool,
            "arguments": arguments,
        }
    )


def _json_rpc_error(request_id: str | int | None, code: int, message: str, data: dict | None = None) -> dict:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def _parse_rpc_envelope(envelope: object) -> tuple[str | int | None, str | None, dict | None, dict | None]:
    if not isinstance(envelope, dict):
        return None, None, None, _json_rpc_error(None, -32600, "Invalid Request")
    request_id = envelope.get("id")
    if isinstance(request_id, bool) or not isinstance(request_id, (str, int)):
        return None, None, None, _json_rpc_error(None, -32600, "A string or integer request id is required")
    if set(envelope) - {"jsonrpc", "id", "method", "params"}:
        return request_id, None, None, _json_rpc_error(request_id, -32600, "Unknown JSON-RPC envelope fields")
    if envelope.get("jsonrpc") != "2.0" or not isinstance(envelope.get("method"), str):
        return request_id, None, None, _json_rpc_error(request_id, -32600, "Invalid JSON-RPC 2.0 envelope")
    params = envelope.get("params", {})
    if not isinstance(params, dict):
        return request_id, None, None, _json_rpc_error(request_id, -32602, "params must be an object")
    return request_id, envelope["method"], params, None


def _tool_list(interface: AgentInterface, request_id: str) -> dict:
    return _dispatch(interface, request_id, "interface.describe", {})["result"]


class NativeToolAdapter:
    """Provider-native function/tool calls mapped to the trusted E-005 dispatcher."""

    def __init__(self, interface: AgentInterface):
        self.interface = interface

    def call(self, name: str, arguments: dict, *, request_id: str = "native-1") -> dict:
        if not isinstance(name, str) or not isinstance(arguments, dict):
            return _dispatch(self.interface, request_id, "", {})
        return _dispatch(self.interface, request_id, name, arguments)


class JsonRpcAdapter:
    """JSON-RPC 2.0 tools/list and tools/call adapter; no notification execution."""

    def __init__(self, interface: AgentInterface):
        self.interface = interface

    def handle(self, envelope: object) -> dict:
        request_id, method, params, error = _parse_rpc_envelope(envelope)
        if error is not None:
            return error
        assert method is not None and params is not None and request_id is not None
        if method == "tools/list":
            if params:
                return _json_rpc_error(request_id, -32602, "tools/list does not accept parameters")
            return {"jsonrpc": "2.0", "id": request_id, "result": _tool_list(self.interface, str(request_id))}
        if method != "tools/call":
            return _json_rpc_error(request_id, -32601, "Method not found")
        if set(params) != {"name", "arguments"}:
            return _json_rpc_error(request_id, -32602, "tools/call requires exactly name and arguments")
        if not isinstance(params["name"], str) or not isinstance(params["arguments"], dict):
            return _json_rpc_error(request_id, -32602, "name must be a string and arguments must be an object")
        result = _dispatch(self.interface, str(request_id), params["name"], params["arguments"])
        return {"jsonrpc": "2.0", "id": request_id, "result": result}


class McpAdapter:
    """MCP-compatible tools/list and tools/call mapping with MCP content results."""

    def __init__(self, interface: AgentInterface):
        self.interface = interface

    def handle(self, envelope: object) -> dict:
        request_id, method, params, error = _parse_rpc_envelope(envelope)
        if error is not None:
            return error
        assert method is not None and params is not None and request_id is not None
        if method == "tools/list":
            if params:
                return _json_rpc_error(request_id, -32602, "tools/list does not accept parameters")
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {"tools": _tool_list(self.interface, str(request_id))["tools"]},
            }
        if method != "tools/call":
            return _json_rpc_error(request_id, -32601, "Method not found")
        if set(params) != {"name", "arguments"}:
            return _json_rpc_error(request_id, -32602, "tools/call requires exactly name and arguments")
        if not isinstance(params["name"], str) or not isinstance(params["arguments"], dict):
            return _json_rpc_error(request_id, -32602, "name must be a string and arguments must be an object")
        result = _dispatch(self.interface, str(request_id), params["name"], params["arguments"])
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "content": [{"type": "text", "text": canonical_json(result)}],
                "isError": not result["ok"],
            },
        }


class CliAdapter:
    """Fixed argv + JSON stdin/stdout adapter; argv is parsed as data, never shell text."""

    def __init__(self, interface: AgentInterface):
        self.interface = interface

    def call(
        self,
        argv: object,
        stdin: object = None,
        *,
        request_id: str = "cli-1",
    ) -> dict:
        if not isinstance(argv, (list, tuple)) or any(not isinstance(item, str) for item in argv):
            return {"exit_code": 64, "stdout_json": None, "stderr": "CLI_ARGV_INVALID"}
        if list(argv) == ["agent-native", "tools", "list", "--compact"]:
            response = _dispatch(self.interface, request_id, "interface.describe", {})
            return {"exit_code": 0, "stdout_json": response, "stderr": ""}
        if (
            len(argv) == 4
            and argv[0] == "agent-native"
            and argv[1] == "tool"
            and argv[3] == "--json"
        ):
            if not isinstance(stdin, dict):
                return {"exit_code": 64, "stdout_json": None, "stderr": "CLI_JSON_OBJECT_REQUIRED"}
            response = _dispatch(self.interface, request_id, argv[2], stdin)
            return {
                "exit_code": 0 if response["ok"] else 2,
                "stdout_json": response,
                "stderr": "",
            }
        return {"exit_code": 64, "stdout_json": None, "stderr": "CLI_USAGE_INVALID"}
