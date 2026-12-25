"""Prospective local protocol policy. No provider, network or process implementation."""

from pilot.release import require_current

from .observe import Observer
from .preflight import isolation_options, verify_start
from .relay import packed, save


def drive(channel, relay, *, neutral_cwd, model, plan, authorization, cancelled=None):
    """Consume a trusted ordered channel. Tests use only recorded-shape stubs.

    channel.call returns one matching response. channel.turn returns one turn ID
    and the ordered notifications through turn/completed. The channel must reject
    retries, additional RPC requests, and any out-of-band events or lost frames.
    Authorization references separately checked host evidence, never inferred from
    an account plan. No credentials, account identity, or raw events are retained.
    """
    require_current("protocol")
    def check_active():
        guard = getattr(channel, "require_active", None)
        if guard is not None:
            guard()
        if cancelled is not None and cancelled.is_set():
            raise RuntimeError("cancelled handoff")

    check_active()
    relay.require_pristine()
    private = relay.path.parent
    if (set(authorization) != {"approval", "assembly", "non_metered", "tool_inventory"}
            or any(type(v) is not str or not v.strip() for v in authorization.values())
            or authorization["assembly"] != relay.assembly
            or not model or not plan or plan == "unknown"):
        raise ValueError("missing independent authorization")
    save(private / "reservation.json", packed(authorization))
    check_active()
    account = channel.call("account/read", {"refreshToken": False})
    if (account.get("requiresOpenaiAuth") is not True
            or account["account"]["type"] != "chatgpt" or account["account"]["planType"] != plan):
        raise ValueError("unapproved account")
    options = dict(isolation_options(), cwd=neutral_cwd, model=model, modelProvider="openai")
    save(private / "startup.json", packed(options))
    check_active()
    response = channel.call("thread/start", options)
    verify_start(response, neutral_cwd=neutral_cwd, model=model, provider="openai")
    save(private / "ack.json", packed({key: response[key] for key in (
        "isolatedDynamicTools", "instructionSources", "runtimeWorkspaceRoots",
        "approvalPolicy", "model", "modelProvider", "sandbox", "serviceTier")}))
    thread = response["thread"]["id"]
    observer = Observer(thread, private)
    next_text = relay.first
    done = False
    try:
        while next_text is not None:
            check_active()
            params = {"threadId": thread, "input": [{"type": "text", "text": next_text}]}
            save(private / f"sent-{len(observer.turns)+1}.txt", next_text.encode())
            check_active()
            turn_id, notifications = channel.turn(params)
            check_active()
            items = []
            parts = []
            message_ids = set()
            status = None
            active = None
            started = set()
            for method, event in notifications:
                check_active()
                if status is not None or event["threadId"] != thread:
                    raise ValueError("unexpected event")
                if method == "turn/completed":
                    if event["turn"]["id"] != turn_id or event["turn"].get("error") is not None:
                        raise ValueError("invalid completion")
                    status = event["turn"]["status"]
                    if status != "completed" or active is not None:
                        raise ValueError("incomplete turn")
                elif event.get("turnId") != turn_id:
                    raise ValueError("unrelated event")
                elif method == "item/completed":
                    item = event["item"]
                    if active != (item["id"], item["type"]):
                        raise ValueError("unmatched item")
                    active = None
                    items.append(event)
                elif method == "item/agentMessage/delta":
                    if active != (event["itemId"], "agentMessage"):
                        raise ValueError("unmatched delta")
                    parts.append(event["delta"])
                    message_ids.add(event["itemId"])
                elif method == "item/started":
                    item = event["item"]
                    if active or item["id"] in started:
                        raise ValueError("unexpected item start")
                    active = (item["id"], item["type"])
                    started.add(item["id"])
                    if item["type"] == "userMessage":
                        if items or item["content"] not in (params["input"],
                                [dict(type="text", text=next_text, text_elements=[])]):
                            raise ValueError("unexpected user content")
                    elif item["type"] == "agentMessage" and item.get("text") != "":
                        raise ValueError("unexpected initial response")
                    elif item["type"] not in ("reasoning", "agentMessage"):
                        raise ValueError("unexpected capability")
                else:
                    raise ValueError("unapproved event")
            check_active()
            history = observer.record(turn_id, items, status)
            if message_ids != {item["item"]["id"] for item in items
                               if item["item"]["type"] == "agentMessage"}:
                raise ValueError("unconfirmed output stream")
            check_active()
            next_text = relay.advance(next_text, "".join(parts), history, guard=check_active)
            check_active()
        done = True
    finally:
        observer.finish(completed=done)
