"""Reduce independent completed client events to public messages only."""

from .relay import packed, save


class Observer:
    """Supply only item/completed notifications from the isolated thread, in order.

    Thread and turn identifiers remain in memory. Any failure invalidates the
    observation. Never persist full events, reasoning or runtime identifiers.
    """

    def __init__(self, thread_id, private):
        if not thread_id:
            raise ValueError("missing thread")
        self.thread_id = thread_id
        self.private = private
        self.turns = set()
        self.history = []
        self.closed = False

    def record(self, turn_id, completed, status):
        if self.closed:
            raise RuntimeError("observation closed")
        self.closed = True
        if not turn_id or turn_id in self.turns or status != "completed":
            raise ValueError("unconfirmed turn")
        self.turns.add(turn_id)
        pair = []
        for event in completed:
            if event["threadId"] != self.thread_id or event["turnId"] != turn_id:
                raise ValueError("unexpected event source")
            item = event["item"]
            kind = item["type"]
            if kind == "reasoning":
                continue
            if not pair and kind == "userMessage":
                part, = item["content"]
                if part["type"] != "text" or part.get("text_elements"):
                    raise ValueError("unexpected context")
                pair.append(dict(role="user", text=part["text"]))
            elif len(pair) == 1 and kind == "agentMessage" and not item.get("memoryCitation"):
                if item.get("phase") not in (None, "final_answer"):
                    raise ValueError("nonterminal message")
                pair.append(dict(role="assistant", text=item["text"]))
            else:
                raise ValueError("unexpected item")
        if len(pair) != 2 or any(type(m["text"]) is not str for m in pair):
            raise ValueError("incomplete observation")
        self.history.extend(pair)
        save(self.private / f"turn-{len(self.turns)}.json", packed(pair))
        self.closed = False
        return self.history.copy()

    def finish(self, *, completed=True):
        save(self.private / "observer.json", packed({"complete": completed is True and not self.closed}))
        save(self.private / "history.json", packed(self.history))
        self.closed = True
