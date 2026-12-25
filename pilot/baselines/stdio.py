"""Single-use binary JSONL adapter. The host owns streams, deadlines and shutdown.

No I/O before drive's first call. After drive returns and the writer at the
other end stops, require finish() before accepting the capture. Any failure
invalidates the session. Never log frames, account data or exception locals.
"""

from pilot.release import require_current

import json

from .preflight import isolation_options, verify_start
from .relay import parse

_LIMIT = 16 << 20
_SUPPRESS = ["thread/status/changed", "account/rateLimits/updated",
             "item/reasoning/summaryTextDelta", "item/reasoning/summaryPartAdded",
             "item/reasoning/textDelta"]


def _check(ok):
    if not ok:
        raise ValueError("unexpected app-server frame or state")


def _fields(obj, required, optional=""):
    _check(type(obj) is dict and set(required.split()) <= obj.keys()
           <= set((required + " " + optional).split()))


def _id(value):
    _check(type(value) is str and value.strip())
    return value


def _encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8") + b"\n"


def _turn(turn, status, items):
    _fields(turn, "id items status", "clientTurnId completedAt durationMs error itemsView rootTurnId startedAt")
    key = _id(turn["id"])
    _check(turn["status"] == status and turn.get("error") is None
           and turn.get("clientTurnId") is None and turn.get("rootTurnId") in (None, key))
    _check(turn.get("itemsView", "full") in ("full", "notLoaded"))
    _check(turn["items"] == ([] if turn.get("itemsView") == "notLoaded" else items))
    return key


def _usage(value):
    _fields(value, "last total", "modelContextWindow")
    window = value.get("modelContextWindow")
    _check(window is None or type(window) is int and window > 0)
    for key in ("last", "total"):
        counts = value[key]
        _fields(counts, "cachedInputTokens inputTokens outputTokens reasoningOutputTokens totalTokens",
                "cacheWriteInputTokens")
        _check(all(type(n) is int and n >= 0 for n in counts.values()))
    return value


class StdioChannel:
    """Synchronous protocol.drive channel. No subprocess or stream discovery."""

    def __init__(self, reader, writer):
        require_current("stdio")
        self._reader = reader
        self._writer = writer
        self._state = "account/read"
        self._seq = 0
        self._turns = set()
        self.usage = []

    def _enter(self, expected):
        state, self._state = self._state, None
        _check(expected == state and state is not None)

    def _write(self, frame):
        require_current("stdio")
        data = _encode(frame)
        _check(len(data) <= _LIMIT and self._writer.write(data) == len(data))
        self._writer.flush()

    def _read(self):
        raw = self._reader.readline(_LIMIT + 1)
        _check(type(raw) is bytes and len(raw) <= _LIMIT and raw.endswith(b"\n"))
        try:
            obj = parse(raw.decode("utf-8"))
            _encode(obj)  # reject nonfinite numbers and unpaired surrogates
        except (ValueError, RecursionError):
            raise ValueError("invalid app-server JSON") from None
        _check(type(obj) is dict)
        return obj

    def _rpc(self, method, params, started=None):
        self._seq += 1
        self._write(dict(id=self._seq, method=method, params=params))
        result = event = None
        while result is None or (started and event is None):
            frame = self._read()
            if "id" in frame:
                _fields(frame, "id result")
                _check(result is None and type(frame["id"]) is int and frame["id"] == self._seq)
                result = frame["result"]
                _check(type(result) is dict)
            else:
                _fields(frame, "method params")
                _check(started and frame["method"] == started and event is None)
                event = frame["params"]
                _check(type(event) is dict)
        return result, event

    def call(self, method, params):
        require_current("stdio")
        self._enter(method)
        if method == "account/read":
            _fields(params, "refreshToken")
            _check(params["refreshToken"] is False)
            init, _ = self._rpc("initialize", dict(
                clientInfo=dict(name="local_client", version="1"),
                capabilities=dict(experimentalApi=True, optOutNotificationMethods=_SUPPRESS)))
            _fields(init, "codexHome platformFamily platformOs userAgent")
            for value in init.values():
                _id(value)
            self._write(dict(method="initialized"))
            result, _ = self._rpc(method, params)
            _fields(result, "account requiresOpenaiAuth", "userId workspaceRouting")
            account = result["account"]
            _fields(account, "type planType email", "workspaceName")
            _check(result["requiresOpenaiAuth"] is True and account["type"] == "chatgpt"
                   and type(account["email"]) is str and _id(account["planType"]) != "unknown")
            self._state = "thread/start"
            return dict(requiresOpenaiAuth=True, account=dict(type="chatgpt", planType=account["planType"]))

        _check(method == "thread/start" and type(params) is dict)
        cwd, model = _id(params.get("cwd")), _id(params.get("model"))
        expected = dict(isolation_options(), cwd=cwd, model=model, modelProvider="openai")
        _check(params == expected and all(type(params[k]) is type(v) for k, v in expected.items()))
        result, started = self._rpc(method, expected, "thread/started")
        _fields(started, "thread")
        _fields(result, "approvalPolicy approvalsReviewer cwd model modelProvider sandbox thread "
                "isolatedDynamicTools instructionSources runtimeWorkspaceRoots",
                "activePermissionProfile disabledPluginIds multiAgentMode reasoningEffort serviceTier")
        _check(result.get("multiAgentMode", "explicitRequestOnly") == "explicitRequestOnly")
        _fields(result["sandbox"], "type networkAccess")
        thread = result["thread"]
        _fields(thread, "cliVersion createdAt cwd ephemeral id modelProvider preview projectId "
                "sessionId source status turns updatedAt environments",
                "agentNickname agentRole attachedToThreadId canAcceptDirectInput daybreakEnabled "
                "daybreakProgramPropagationEnrolled extra forkedFromId gitInfo historyMode model "
                "name originator parentThreadId path reasoningEffort recencyAt section "
                "sectionEnteredAt threadSource")
        _check(started["thread"] == thread and thread["preview"] == ""
               and thread.get("extra") in (None, {})
               and all(thread.get(k) is None for k in ("agentRole", "agentNickname", "name"))
               and all(thread.get(k) is None or thread[k] is False for k in
                       ("daybreakEnabled", "daybreakProgramPropagationEnrolled"))
               and thread.get("status") in ({"type": "idle"}, {"type": "notLoaded"})
               and thread.get("source") in ("appServer", "cli", "exec")
               and thread.get("model") in (None, model))
        verify_start(result, neutral_cwd=cwd, model=model, provider="openai")
        self._thread = _id(thread.get("id"))
        self._state = "turn/start"
        return result

    def turn(self, params):
        require_current("stdio")
        self._enter("turn/start")
        _fields(params, "threadId input")
        parts = params["input"]
        _check(params["threadId"] == self._thread and type(parts) is list and len(parts) == 1)
        _fields(parts[0], "type text")
        _check(parts[0]["type"] == "text" and type(parts[0]["text"]) is str)
        result, started = self._rpc("turn/start", params, "turn/started")
        _fields(result, "turn")
        _fields(started, "threadId turn")
        key = _turn(result["turn"], "inProgress", [])
        _check(key not in self._turns and started["threadId"] == self._thread
               and _turn(started["turn"], "inProgress", []) == key)
        self._turns.add(key)
        events = self._events(key, parts[0]["text"])
        self._state = "turn/start"
        return key, events

    def _events(self, key, text):
        events, items, chunks = [], [], []
        seen = set()
        active = None
        while True:
            frame = self._read()
            _fields(frame, "method params")
            method, event = frame["method"], frame["params"]
            _check(type(event) is dict and event.get("threadId") == self._thread)
            if method == "turn/completed":
                _fields(event, "threadId turn")
                _check(active is None and items and items[-1]["type"] == "agentMessage"
                       and _turn(event["turn"], "completed", items) == key)
                events.append((method, event))
                return events
            _check(event.get("turnId") == key)
            if method == "thread/tokenUsage/updated":
                _fields(event, "threadId turnId tokenUsage")
                self.usage.append(_usage(event["tokenUsage"]))
                continue
            events.append((method, event))
            if method == "item/agentMessage/delta":
                _fields(event, "threadId turnId itemId delta")
                _check(active == ("agentMessage", event["itemId"]) and type(event["delta"]) is str)
                chunks.append(event["delta"])
                continue
            _check(method in ("item/started", "item/completed"))
            opening = method == "item/started"
            clock = "startedAtMs" if opening else "completedAtMs"
            _fields(event, "threadId turnId item " + clock, "" if opening else "contentTokenCount")
            _check(type(event[clock]) is int)
            count = event.get("contentTokenCount")
            _check(count is None or type(count) is int and count >= 0)
            item = event["item"]
            _check(type(item) is dict)
            kind, ident = item.get("type"), _id(item.get("id"))
            common = "type id startedAtMs completedAtMs"
            if kind == "userMessage":
                _fields(item, "content", common + " clientId")
                _check(not items and item["content"] in ([dict(type="text", text=text)],
                                                        [dict(type="text", text=text, text_elements=[])]))
            elif kind == "reasoning":
                _fields(item, "type id", "startedAtMs completedAtMs content summary")
                _check(items and items[-1]["type"] != "agentMessage")
                for field in ("content", "summary"):
                    values = item.get(field, [])
                    _check(type(values) is list and all(type(v) is str for v in values))
            else:
                _check(kind == "agentMessage" and items and items[-1]["type"] != kind)
                _fields(item, "text", common + " delivery fileEnvironment memoryCitation moderation phase questions")
                _check(item.get("phase") in (None, "final_answer") and item.get("questions") in (None, [])
                       and all(item.get(k) is None for k in
                               ("delivery", "fileEnvironment", "memoryCitation", "moderation")))
                _check(item["text"] == "" if opening else chunks and item["text"] == "".join(chunks))
            if opening:
                _check(active is None and ident not in seen)
                seen.add(ident)
                active = kind, ident
            else:
                _check(active == (kind, ident))
                items.append(item)
                active = None

    def finish(self):
        """Host must enforce a deadline and require EOF after peer shutdown."""
        self._enter("turn/start")
        _check(self._turns and self._reader.read(1) == b"")
