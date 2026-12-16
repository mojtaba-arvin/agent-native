from __future__ import annotations

import json
from typing import Any


PROTOCOL_VERSION = "0.1"


class ProtocolAdapterError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _object(value: Any, message: str) -> dict:
    if not isinstance(value, dict):
        raise ProtocolAdapterError("REQUEST_SHAPE", message)
    return value


def _strict_json(value: str) -> Any:
    def reject_constant(_value: str):
        raise ValueError("non-finite JSON values are not supported")

    return json.loads(value, parse_constant=reject_constant)


def _canonical_request(request_id: Any, tool: Any, arguments: Any) -> dict:
    if not isinstance(request_id, str) or not request_id.strip():
        raise ProtocolAdapterError("REQUEST_ID", "A non-empty string request id is required.")
    if not isinstance(tool, str) or not tool.strip() or not isinstance(arguments, dict):
        raise ProtocolAdapterError("REQUEST_SHAPE", "A tool name and object arguments are required.")
    return {
        "protocol_version": PROTOCOL_VERSION,
        "request_id": request_id,
        "tool": tool,
        "arguments": arguments,
    }


def decode_native(payload: Any) -> dict:
    return _object(payload, "Native request must be an object.")


def decode_jsonrpc(payload: Any) -> dict:
    request = _object(payload, "JSON-RPC request must be an object.")
    if set(request) != {"jsonrpc", "id", "method", "params"}:
        raise ProtocolAdapterError("ENVELOPE_FIELDS", "JSON-RPC envelope contains missing or unknown fields.")
    if request["jsonrpc"] != "2.0" or request["method"] != "agent_native.call":
        raise ProtocolAdapterError("JSONRPC_METHOD", "Unsupported JSON-RPC version or method.")
    params = _object(request["params"], "JSON-RPC params must be an object.")
    if set(params) != {"tool", "arguments"}:
        raise ProtocolAdapterError("ARGUMENT_FIELDS", "JSON-RPC params contain missing or unknown fields.")
    return _canonical_request(request["id"], params["tool"], params["arguments"])


def decode_mcp(payload: Any) -> dict:
    request = _object(payload, "MCP request must be an object.")
    if set(request) != {"jsonrpc", "id", "method", "params"}:
        raise ProtocolAdapterError("ENVELOPE_FIELDS", "MCP envelope contains missing or unknown fields.")
    if request["jsonrpc"] != "2.0" or request["method"] != "tools/call":
        raise ProtocolAdapterError("MCP_METHOD", "Unsupported MCP JSON-RPC version or method.")
    params = _object(request["params"], "MCP tools/call params must be an object.")
    if set(params) != {"name", "arguments"}:
        raise ProtocolAdapterError("ARGUMENT_FIELDS", "MCP tools/call params contain missing or unknown fields.")
    return _canonical_request(request["id"], params["name"], params["arguments"])


def decode_cli(argv: Any) -> dict:
    if not isinstance(argv, (list, tuple)) or len(argv) != 8:
        raise ProtocolAdapterError("CLI_ARGUMENTS", "Expected the fixed agent-native tool call argv form.")
    if list(argv[:3]) != ["agent-native", "tool", "call"]:
        raise ProtocolAdapterError("CLI_COMMAND", "Unsupported CLI command.")
    if argv[3] != "--tool" or argv[5] != "--request-id" or argv[7] != "--arguments-json":
        raise ProtocolAdapterError("CLI_ARGUMENTS", "CLI flags are missing, reordered, or unsupported.")
    try:
        arguments = _strict_json(argv[6])
    except (TypeError, ValueError, json.JSONDecodeError) as error:
        raise ProtocolAdapterError("CLI_JSON", "CLI arguments must be strict finite JSON.") from error
    return _canonical_request(argv[4], argv[3 + 1], arguments)


def encode_response(transport: str, response: dict) -> Any:
    if transport == "native":
        return response
    if transport == "jsonrpc":
        return {"jsonrpc": "2.0", "id": response["request_id"], "result": response}
    if transport == "mcp":
        text = json.dumps(response, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        return {
            "jsonrpc": "2.0",
            "id": response["request_id"],
            "result": {
                "content": [{"type": "text", "text": text}],
                "structuredContent": response,
                "isError": not response["ok"],
            },
        }
    if transport == "cli":
        return json.dumps(response, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    raise ProtocolAdapterError("UNKNOWN_TRANSPORT", f"Unknown transport {transport!r}.")


def normalize_response(transport: str, payload: Any) -> dict:
    if transport == "native":
        return _object(payload, "Native response must be an object.")
    if transport == "jsonrpc":
        envelope = _object(payload, "JSON-RPC response must be an object.")
        if set(envelope) != {"jsonrpc", "id", "result"} or envelope["jsonrpc"] != "2.0":
            raise ProtocolAdapterError("JSONRPC_RESPONSE", "Malformed JSON-RPC response envelope.")
        return _object(envelope["result"], "JSON-RPC result must be an object.")
    if transport == "mcp":
        envelope = _object(payload, "MCP response must be an object.")
        if set(envelope) != {"jsonrpc", "id", "result"} or envelope["jsonrpc"] != "2.0":
            raise ProtocolAdapterError("MCP_RESPONSE", "Malformed MCP response envelope.")
        result = _object(envelope["result"], "MCP result must be an object.")
        if set(result) != {"content", "structuredContent", "isError"}:
            raise ProtocolAdapterError("MCP_RESPONSE", "MCP result contains missing or unknown fields.")
        return _object(result["structuredContent"], "MCP structuredContent must be an object.")
    if transport == "cli":
        if not isinstance(payload, str):
            raise ProtocolAdapterError("CLI_RESPONSE", "CLI response must be JSON text.")
        try:
            return _object(_strict_json(payload), "CLI response JSON must be an object.")
        except (TypeError, ValueError, json.JSONDecodeError) as error:
            raise ProtocolAdapterError("CLI_RESPONSE", "CLI response is not strict JSON.") from error
    raise ProtocolAdapterError("UNKNOWN_TRANSPORT", f"Unknown transport {transport!r}.")


def invoke(interface, transport: str, payload: Any, *, context: dict | None = None) -> Any:
    decoders = {
        "native": decode_native,
        "jsonrpc": decode_jsonrpc,
        "mcp": decode_mcp,
        "cli": decode_cli,
    }
    decoder = decoders.get(transport)
    if decoder is None:
        raise ProtocolAdapterError("UNKNOWN_TRANSPORT", f"Unknown transport {transport!r}.")
    try:
        request = decoder(payload)
        response = interface.handle(request, context=context)
    except ProtocolAdapterError as error:
        request_id = "invalid"
        if isinstance(payload, dict) and isinstance(payload.get("id"), str) and payload["id"].strip():
            request_id = payload["id"]
        elif isinstance(payload, dict) and isinstance(payload.get("request_id"), str) and payload["request_id"].strip():
            request_id = payload["request_id"]
        response = {
            "protocol_version": PROTOCOL_VERSION,
            "request_id": request_id,
            "ok": False,
            "result": None,
            "diagnostics": [{
                "code": error.code,
                "message": error.message,
                "source_span": None,
                "fix_hint": None,
            }],
            "next_actions": [],
        }
    return encode_response(transport, response)


def request_for(transport: str, request_id: str, tool: str, arguments: dict) -> Any:
    if transport == "native":
        return _canonical_request(request_id, tool, arguments)
    if transport == "jsonrpc":
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "agent_native.call",
            "params": {"tool": tool, "arguments": arguments},
        }
    if transport == "mcp":
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        }
    if transport == "cli":
        arguments_json = json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        return ["agent-native", "tool", "call", "--tool", tool, "--request-id", request_id, "--arguments-json", arguments_json]
    raise ProtocolAdapterError("UNKNOWN_TRANSPORT", f"Unknown transport {transport!r}.")
