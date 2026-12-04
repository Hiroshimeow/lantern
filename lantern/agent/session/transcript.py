"""Canonical transcript parsing, reconciliation, and paging."""
from __future__ import annotations

import json
import re
from typing import Any, Optional


def extract_message_structured(msg: dict[str, Any]) -> dict[str, Any]:
    """Safely extract text, thinking, tool calls, tool results, and subagent notifications
    from any Pi RPC or JSONL message without ever producing '[object Object]'."""
    if not isinstance(msg, dict):
        return {"role": "system", "text": str(msg or ""), "thinking": "", "tools": [], "subagents": []}

    role = str(msg.get("role") or "system")
    content = msg.get("content")
    text_parts: list[str] = []
    thinking_parts: list[str] = []
    tools: list[dict[str, Any]] = []

    if isinstance(content, str):
        text_parts.append(content)
    elif isinstance(content, list):
        for item in content:
            if isinstance(item, str):
                text_parts.append(item)
            elif isinstance(item, dict):
                btype = str(item.get("type") or "")
                if btype == "text":
                    text_parts.append(str(item.get("text") or item.get("content") or ""))
                elif btype in ("thinking", "reasoning"):
                    thinking_parts.append(str(item.get("thinking") or item.get("text") or ""))
                elif btype in ("toolCall", "tool_use", "tool_call"):
                    tools.append({
                        "id": str(item.get("id") or item.get("toolCallId") or ""),
                        "name": str(item.get("name") or item.get("toolName") or "tool"),
                        "arguments": item.get("arguments") or item.get("input") or item.get("args") or {},
                    })
                elif btype in ("toolResult", "tool_result"):
                    inner = item.get("content")
                    if isinstance(inner, list):
                        inner_txt = "\n".join(
                            str(p.get("text") or "") if isinstance(p, dict) else str(p)
                            for p in inner
                        )
                    elif isinstance(inner, dict):
                        try:
                            inner_txt = json.dumps(inner, ensure_ascii=False)
                        except Exception:
                            inner_txt = str(inner)
                    else:
                        inner_txt = str(inner or item.get("text") or "")
                    tr_entry: dict[str, Any] = {
                        "id": str(item.get("toolUseId") or item.get("toolCallId") or ""),
                        "name": str(item.get("toolName") or "result"),
                        "result": inner_txt,
                        "isError": bool(item.get("isError")),
                    }
                    if isinstance(item.get("details"), dict):
                        tr_entry["details"] = item["details"]
                    tools.append(tr_entry)
                elif isinstance(item.get("text"), str):
                    text_parts.append(item["text"])
                elif isinstance(item.get("content"), str):
                    text_parts.append(item["content"])
                elif isinstance(item.get("nested"), list):
                    for sub_item in item["nested"]:
                        if isinstance(sub_item, dict):
                            sub_txt = sub_item.get("text") or sub_item.get("content")
                            if isinstance(sub_txt, str):
                                text_parts.append(sub_txt)
    elif isinstance(content, dict):
        if isinstance(content.get("text"), str):
            text_parts.append(content["text"])
        else:
            text_parts.append(json.dumps(content, ensure_ascii=False))

    if not text_parts and isinstance(msg.get("text"), str):
        text_parts.append(msg["text"])
    if not text_parts and isinstance(msg.get("displayText"), str):
        text_parts.append(msg["displayText"])
    if not thinking_parts and isinstance(msg.get("thinking"), str) and msg["thinking"]:
        thinking_parts.append(msg["thinking"])
    if not tools and isinstance(msg.get("tools"), list):
        tools.extend(t for t in msg["tools"] if isinstance(t, dict))
    if not tools and isinstance(msg.get("toolCalls"), list):
        tools.extend(t for t in msg["toolCalls"] if isinstance(t, dict))

    full_text = "\n".join(p for p in text_parts if p is not None)
    subagents = parse_task_notifications(full_text)

    # Build chronological steps from content blocks so UI renders [text -> box(thinking,skill,tools) -> subagent -> text]
    steps: list[dict[str, Any]] = []
    if isinstance(msg.get("steps"), list) and msg["steps"]:
        steps = [dict(s) for s in msg["steps"] if isinstance(s, dict)]
    elif role == "assistant" and isinstance(content, list):
        cur_step: dict[str, Any] = {"textBeforeBox": "", "thinking": "", "toolCalls": [], "subagents": [], "textAfterBox": ""}
        saw_tool_result_in_step = False
        for item in content:
            if not isinstance(item, dict):
                continue
            btype = str(item.get("type") or "")
            if btype in ("thinking", "reasoning"):
                thk_str = str(item.get("thinking") or item.get("text") or "").strip()
                if not thk_str:
                    continue
                if cur_step["toolCalls"] and saw_tool_result_in_step and cur_step["textAfterBox"]:
                    steps.append(cur_step)
                    cur_step = {"textBeforeBox": "", "thinking": thk_str, "toolCalls": [], "subagents": [], "textAfterBox": ""}
                    saw_tool_result_in_step = False
                else:
                    cur_step["thinking"] = f"{cur_step['thinking']}\n{thk_str}".strip() if cur_step["thinking"] else thk_str
            elif btype == "text":
                txt_str = str(item.get("text") or item.get("content") or "").strip()
                if not txt_str:
                    continue
                if cur_step["toolCalls"]:
                    if saw_tool_result_in_step:
                        steps.append(cur_step)
                        cur_step = {"textBeforeBox": txt_str, "thinking": "", "toolCalls": [], "subagents": [], "textAfterBox": ""}
                        saw_tool_result_in_step = False
                    else:
                        cur_step["textAfterBox"] = f"{cur_step['textAfterBox']}\n\n{txt_str}".strip() if cur_step["textAfterBox"] else txt_str
                else:
                    cur_step["textBeforeBox"] = f"{cur_step['textBeforeBox']}\n\n{txt_str}".strip() if cur_step["textBeforeBox"] else txt_str
            elif btype in ("toolCall", "tool_use", "tool_call"):
                if saw_tool_result_in_step and (cur_step["textAfterBox"]):
                    steps.append(cur_step)
                    cur_step = {"textBeforeBox": "", "thinking": "", "toolCalls": [], "subagents": [], "textAfterBox": ""}
                    saw_tool_result_in_step = False
                cur_step["toolCalls"].append({
                    "id": str(item.get("id") or item.get("toolCallId") or ""),
                    "name": str(item.get("name") or item.get("toolName") or "tool"),
                    "arguments": item.get("arguments") or item.get("input") or item.get("args") or {},
                })
            elif btype in ("toolResult", "tool_result"):
                saw_tool_result_in_step = True
                inner = item.get("content")
                if isinstance(inner, list):
                    inner_txt = "\n".join(str(p.get("text") or "") if isinstance(p, dict) else str(p) for p in inner)
                elif isinstance(inner, dict):
                    try:
                        inner_txt = json.dumps(inner, ensure_ascii=False)
                    except Exception:
                        inner_txt = str(inner)
                else:
                    inner_txt = str(inner or item.get("text") or "")
                tr_id = str(item.get("toolUseId") or item.get("toolCallId") or "")
                tr_name = str(item.get("toolName") or "result")
                matched = False
                for tc in cur_step["toolCalls"]:
                    if tr_id and tc.get("id") == tr_id and "result" not in tc:
                        tc["result"] = inner_txt
                        tc["isError"] = bool(item.get("isError"))
                        if isinstance(item.get("details"), dict):
                            tc["details"] = item["details"]
                        matched = True
                        break
                if not matched:
                    tr_entry: dict[str, Any] = {
                        "id": tr_id,
                        "name": tr_name,
                        "result": inner_txt,
                        "isError": bool(item.get("isError")),
                    }
                    if isinstance(item.get("details"), dict):
                        tr_entry["details"] = item["details"]
                    cur_step["toolCalls"].append(tr_entry)
        if cur_step["textBeforeBox"] or cur_step["thinking"] or cur_step["toolCalls"] or cur_step["textAfterBox"]:
            # If the final step has NO toolCalls, move textBeforeBox to textAfterBox so any final thinking box sits above the final response
            if not cur_step["toolCalls"] and cur_step["textBeforeBox"] and not cur_step["textAfterBox"]:
                cur_step["textAfterBox"] = cur_step["textBeforeBox"]
                cur_step["textBeforeBox"] = ""
            steps.append(cur_step)

    return {
        "id": str(msg.get("id") or ""),
        "role": role,
        "text": full_text,
        "thinking": "\n".join(t for t in thinking_parts if t),
        "tools": tools,
        "subagents": subagents,
        "steps": steps,
        "timestamp": msg.get("timestamp") or msg.get("createdAt"),
        "usage": msg.get("usage") if isinstance(msg.get("usage"), dict) else None,
    }


_TASK_NOTIFICATION_RE = re.compile(
    r"<task-notification>([\s\S]*?)</task-notification>"
    r"(?:\s*Full transcript available at:\s*([^\r\n<]+))?",
    re.IGNORECASE,
)


def _xml_tag(block: str, tag: str) -> str:
    m = re.search(rf"<{tag}>([\s\S]*?)</{tag}>", block, re.IGNORECASE)
    return m.group(1).strip() if m else ""


def parse_task_notifications(text: str) -> list[dict[str, Any]]:
    """Parse <task-notification> blocks from subagent outputs into structured dicts."""
    if not text or "<task-notification>" not in text:
        return []
    results: list[dict[str, Any]] = []
    for match in _TASK_NOTIFICATION_RE.finditer(text):
        body = match.group(1) or ""
        transcript_tail = (match.group(2) or "").strip()
        usage_raw = _xml_tag(body, "usage")
        output_file = _xml_tag(body, "output-file") or transcript_tail
        results.append({
            "taskId": _xml_tag(body, "task-id"),
            "toolUseId": _xml_tag(body, "tool-use-id"),
            "outputFile": output_file,
            "status": _xml_tag(body, "status") or "Done",
            "summary": _xml_tag(body, "summary"),
            "result": _xml_tag(body, "result"),
            "usage": {
                "totalTokens": int(_xml_tag(usage_raw, "total_tokens") or 0) if _xml_tag(usage_raw, "total_tokens").isdigit() else 0,
                "toolUses": int(_xml_tag(usage_raw, "tool_uses") or 0) if _xml_tag(usage_raw, "tool_uses").isdigit() else 0,
                "contextPercent": int(_xml_tag(usage_raw, "context_percent") or 0) if _xml_tag(usage_raw, "context_percent").isdigit() else 0,
                "durationMs": int(_xml_tag(usage_raw, "duration_ms") or 0) if _xml_tag(usage_raw, "duration_ms").isdigit() else 0,
            },
        })
    return results


class TranscriptPipeline:
    """Parse, coalesce, reconcile, and page canonical Lantern transcripts.

    This component is intentionally stateless. Pi transport and session storage
    remain separate; callers provide message collections and receive defensive
    transport views without mutating the underlying transcript.
    """

    @staticmethod
    def message_to_chronological_blocks(
        item: dict[str, Any],
    ) -> list[dict[str, Any]]:
        content = item.get("content")
        if isinstance(content, list):
            return [
                dict(block)
                if isinstance(block, dict)
                else {"type": "text", "text": str(block)}
                for block in content
            ]
        struct = extract_message_structured(item)
        blocks: list[dict[str, Any]] = []
        if struct["thinking"]:
            blocks.append({"type": "thinking", "thinking": struct["thinking"]})
        if struct["text"] and struct["tools"]:
            blocks.append({"type": "text", "text": struct["text"]})
        for tool in struct["tools"]:
            if "result" in tool:
                block: dict[str, Any] = {
                    "type": "toolResult",
                    "toolCallId": tool.get("id", ""),
                    "toolName": tool.get("name", "tool"),
                    "content": tool.get("result", ""),
                    "isError": bool(tool.get("isError")),
                }
                if isinstance(tool.get("details"), dict):
                    block["details"] = tool["details"]
                blocks.append(block)
            else:
                blocks.append(
                    {
                        "type": "toolCall",
                        "id": tool.get("id", ""),
                        "name": tool.get("name", "tool"),
                        "arguments": tool.get("arguments") or {},
                    }
                )
        if struct["text"] and not struct["tools"]:
            blocks.append({"type": "text", "text": struct["text"]})
        return blocks

    def coalesce(
        self,
        raw_list: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Merge assistant sub-turns while preserving chronological blocks."""
        out: list[dict[str, Any]] = []
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role") or "assistant")
            struct = extract_message_structured(item)
            if role in ("toolResult", "tool"):
                tool_result: dict[str, Any] = {
                    "type": "toolResult",
                    "toolCallId": str(
                        item.get("toolCallId") or item.get("toolUseId") or ""
                    ),
                    "toolName": str(
                        item.get("toolName") or item.get("name") or "result"
                    ),
                    "content": struct["text"],
                    "isError": bool(item.get("isError")),
                }
                if isinstance(item.get("details"), dict):
                    tool_result["details"] = item["details"]
                if out and str(out[-1].get("role") or "") == "assistant":
                    previous = self.message_to_chronological_blocks(out[-1])
                    previous.append(tool_result)
                    updated = dict(out[-1])
                    updated["content"] = previous
                    updated.pop("steps", None)
                    out[-1] = updated
                continue
            if role == "assistant":
                if (
                    not struct["text"]
                    and not struct["thinking"]
                    and not struct["tools"]
                    and not item.get("errorMessage")
                ):
                    continue
                if out and str(out[-1].get("role") or "") == "assistant":
                    previous = self.message_to_chronological_blocks(out[-1])
                    current = self.message_to_chronological_blocks(item)
                    updated = dict(out[-1])
                    updated["content"] = previous + current
                    updated.pop("steps", None)
                    if isinstance(item.get("usage"), dict):
                        updated["usage"] = item["usage"]
                    out[-1] = updated
                    continue
            out.append(dict(item))
        return out

    def reconcile(
        self,
        rpc_messages: list[dict[str, Any]],
        local_messages: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Choose the more complete canonical source deterministically."""
        rpc = self.coalesce(rpc_messages)
        local = self.coalesce(local_messages)
        if not local:
            return rpc
        if not rpc:
            return local
        rpc_assistants = sum(
            1 for message in rpc if str(message.get("role") or "") == "assistant"
        )
        local_assistants = sum(
            1 for message in local if str(message.get("role") or "") == "assistant"
        )
        if local_assistants > rpc_assistants or len(local) > len(rpc):
            return local
        return rpc

    def paginate(
        self,
        messages: list[dict[str, Any]],
        *,
        before_index: Optional[int] = None,
        limit_messages: int = 24,
        max_bytes: int = 512_000,
        tool_preview_chars: int = 1200,
    ) -> dict[str, Any]:
        """Build a count- and byte-bounded transport page without mutation."""
        total = len(messages)
        end_index = (
            total
            if before_index is None
            else max(0, min(total, int(before_index)))
        )
        limit = max(1, min(100, int(limit_messages or 24)))
        byte_limit = max(32_000, min(4_000_000, int(max_bytes or 512_000)))
        preview_limit = max(200, int(tool_preview_chars or 1200))

        collected: list[dict[str, Any]] = []
        used_bytes = 0
        start_index = end_index
        for index in range(end_index - 1, -1, -1):
            raw_message = messages[index]
            if not isinstance(raw_message, dict):
                continue
            parsed = extract_message_structured(raw_message)
            role = str(
                parsed.get("role") or raw_message.get("role") or "assistant"
            )
            text = str(parsed.get("text") or "")
            thinking = str(parsed.get("thinking") or "")
            text_truncated = False
            full_text_length = len(text)
            if full_text_length > 80_000:
                text = (
                    text[:80_000]
                    + f"\n\n... [Preview truncated at 80,000 / "
                    f"{full_text_length:,} chars]"
                )
                text_truncated = True
            if len(thinking) > 40_000:
                thinking = thinking[:40_000] + "\n... [Thinking preview truncated]"

            tools: list[dict[str, Any]] = []
            for tool_index, tool in enumerate(parsed.get("tools") or []):
                tool_copy = dict(tool)
                if "result" in tool_copy:
                    result = str(tool_copy.get("result") or "")
                    full_length = len(result)
                    if full_length > preview_limit:
                        tool_copy["result"] = result[:preview_limit]
                        tool_copy["truncated"] = True
                        tool_copy["fullLength"] = full_length
                        tool_copy["msgIndex"] = index
                        tool_copy["toolIndex"] = tool_index
                else:
                    arguments = json.dumps(
                        tool_copy.get("arguments") or {},
                        ensure_ascii=False,
                    )
                    if len(arguments) > preview_limit:
                        tool_copy["arguments"] = (
                            arguments[:preview_limit] + "... [truncated]"
                        )
                tools.append(tool_copy)

            view: dict[str, Any] = {
                "role": role,
                "text": text,
                "thinking": thinking,
                "toolCalls": tools,
                "subagents": parsed.get("subagents") or [],
                "steps": parsed.get("steps") or [],
                "_msgIndex": index,
            }
            if text_truncated:
                view["textTruncated"] = True
                view["fullTextLength"] = full_text_length
            if isinstance(raw_message.get("usage"), dict):
                view["usage"] = raw_message["usage"]
            if isinstance(raw_message.get("context"), dict):
                view["context"] = raw_message["context"]
            elif role == "user":
                raw_content = str(
                    raw_message.get("content") or raw_message.get("text") or ""
                )
                if "<lantern_context>" in raw_content:
                    view["content"] = raw_content[:80_000]

            serialized = json.dumps(view, ensure_ascii=False)
            try:
                item_bytes = len(serialized.encode("utf-8"))
            except UnicodeEncodeError:
                # A legacy JSONL record can contain explicit UTF-16 surrogate
                # code units. Escape them for sizing instead of crashing history.
                item_bytes = len(
                    json.dumps(view, ensure_ascii=True).encode("ascii")
                )
            if collected and (
                len(collected) >= limit
                or used_bytes + item_bytes > byte_limit
            ):
                break
            collected.append(view)
            used_bytes += item_bytes
            start_index = index

        collected.reverse()
        return {
            "messages": collected,
            "totalMessages": total,
            "startIndex": start_index,
            "oldestIndex": start_index,
            "endIndex": end_index,
            "hasMoreOlder": start_index > 0,
            "olderCount": start_index,
            "pageBytes": used_bytes,
        }

    @staticmethod
    def full_output(
        messages: list[dict[str, Any]],
        message_index: int,
        tool_index: int = 0,
    ) -> dict[str, Any]:
        """Return an exact tool result or message text from canonical history."""
        if message_index < 0 or message_index >= len(messages):
            raise IndexError("Message index out of range")
        parsed = extract_message_structured(messages[message_index])
        tools = parsed.get("tools") or []
        if 0 <= tool_index < len(tools):
            target = tools[tool_index]
            result = str(target.get("result") or "")
            return {
                "ok": True,
                "msgIndex": message_index,
                "toolIndex": tool_index,
                "name": target.get("name", "tool"),
                "result": result,
                "content": result,
                "isError": bool(target.get("isError")),
            }
        return {
            "ok": True,
            "msgIndex": message_index,
            "toolIndex": tool_index,
            "text": str(parsed.get("text") or ""),
        }
