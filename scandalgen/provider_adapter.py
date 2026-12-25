"""Optional synchronous planner adapter.

    from scandalgen import F
    from scandalgen.provider_adapter import make_provider

    case = F(graph, company, fraud, provider=make_provider(send, timeout=15))

Supply a synchronous send(*, messages, timeout) that accepts one user message
in a list, enforces the timeout in seconds and returns {"text": raw_reply}.
The prompt and reply pass through unchanged. Transport exceptions propagate.
F handles validation, declines and repair. Keep secrets out of logged text.
"""


def make_provider(transport, *, timeout: float):
    """Bind a transport and timeout to the planner's single-argument interface."""
    def provider(prompt: str) -> str:
        messages = [{"role": "user", "content": prompt}]
        return transport(messages=messages, timeout=timeout)["text"]

    return provider
