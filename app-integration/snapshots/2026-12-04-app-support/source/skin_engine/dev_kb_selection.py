"""Development-only selector adapter. The member evaluation identity stays stable."""
from copy import deepcopy

from .kb_preview import dialogue


class _SelectorTransport:
    mode = "afa_selector"

    def __init__(self, select):
        self.select = select

    def generate_choice(self, packet):
        return self.select(deepcopy(packet))


def evaluate(bridge, doc, transport=None, turn=None, *, choice_only=False, question_selector=None):
    if question_selector is None:
        return dialogue.evaluate(bridge, doc, transport, turn, choice_only=choice_only)
    if not choice_only or transport is not None:
        raise ValueError("The question selector requires choice-only mode without a model transport")
    result = dialogue.evaluate(bridge, doc, _SelectorTransport(question_selector), turn, choice_only=True)
    agent = result["agent"]
    if agent["mode"] == "code_fallback":
        agent["mode"] = "code_policy"
        agent["trace"].update(mode="code_policy", reason="invalid_or_unavailable_selector")
    return result
