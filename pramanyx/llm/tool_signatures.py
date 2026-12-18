"""Round-trip Gemini tool metadata for clients that keep only OpenAI call fields."""
from collections import OrderedDict
import json
from threading import Lock
from time import monotonic

from pramanyx.org.context import current_org_id

# Provider-generated ids only. Never store prompts, arguments, or tool outputs.
_cache: OrderedDict[tuple, tuple[float, str]] = OrderedDict()
_lock = Lock()


class ToolSignatures:
    def __init__(self, model: str, session: str):
        from pramanyx.workspace.context import current_workspace_id
        self.scope = (current_org_id(), current_workspace_id(), session, model)

    def _key(self, call):
        if not isinstance(call, dict):
            return None
        function = call.get("function")
        name = function.get("name") if isinstance(function, dict) else None
        uid = call.get("id")
        if all(isinstance(v, str) and 0 < len(v) <= 256 for v in (uid, name)):
            return (*self.scope, uid, name)
        return None

    def capture(self, raw: bytes):
        if b"thought_signature" not in raw:
            return
        try:
            data = json.loads(raw)
        except ValueError:
            return
        for choice in data.get("choices") or []:
            message = choice.get("delta") or choice.get("message") or {}
            for call in message.get("tool_calls") or []:
                key = self._key(call)
                if not key:
                    continue
                signature = ((call.get("extra_content") or {}).get("google") or {}).get("thought_signature")
                if isinstance(signature, str) and 0 < len(signature) <= 32768:
                    with _lock:
                        _cache[key] = (monotonic() + 1800, signature)
                        _cache.move_to_end(key)
                        while len(_cache) > 512:
                            _cache.popitem(last=False)

    def restore(self, messages):
        for message in messages:
            if not isinstance(message, dict) or message.get("role") != "assistant":
                continue
            for call in message.get("tool_calls") or []:
                key = self._key(call)
                if not key or call.get("extra_content"):
                    continue
                with _lock:
                    expires, signature = _cache.get(key, (0, ""))
                    if expires <= monotonic():
                        _cache.pop(key, None)
                        continue
                call["extra_content"] = {"google": {"thought_signature": signature}}
