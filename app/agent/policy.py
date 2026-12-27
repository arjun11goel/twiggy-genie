"""Decisions that must not be left to the model: did the user agree, and is there enough to act on."""

import re
from typing import Literal

from ..catalog import Catalog
from .constraints import Constraints

Reply = Literal["yes", "no", "other"]

_YES_WORDS = {
    "yes",
    "y",
    "yeah",
    "yep",
    "yup",
    "ya",
    "sure",
    "ok",
    "okay",
    "confirm",
    "confirmed",
    "haan",
    "han",
    "ha",
    "haa",
    "ji",
    "theek",
    "thik",
    "done",
    "absolutely",
    "definitely",
    "proceed",
    "bilkul",
}
# Words that may surround a yes without changing what it means.
_FILLER = {
    "please",
    "pls",
    "place",
    "order",
    "it",
    "the",
    "this",
    "that",
    "go",
    "ahead",
    "do",
    "and",
    "now",
    "thanks",
    "thank",
    "you",
    "i",
    "again",
    "kar",
    "karo",
    "dijiye",
    "de",
    "hai",
    "is",
    "fine",
    "good",
    "looks",
    "great",
    "perfect",
    "all",
    "correct",
    "right",
    "my",
    "for",
    "me",
    "am",
    "bhai",
    "yaar",
    "book",
}
_YES_PHRASES = {
    "go ahead",
    "place it",
    "place the order",
    "place order",
    "order it",
    "do it",
    "order kar do",
    "kar do",
    "book it",
    "looks good",
    "place my order",
    "order karo",
}
_NO_WORDS = {
    "no",
    "nope",
    "nah",
    "nahi",
    "nahin",
    "mat",
    "stop",
    "wait",
    "dont",
    "don't",
    "cancel",
    "ruko",
    "not",
    "never",
}


def classify_reply(text: str) -> Reply:
    """Read the answer to "shall I place this order?".

    Only an unmixed yes counts. "Yes, but make it two" is an edit, so the user sees a new preview.
    """
    words = re.findall(r"[a-z']+|\d+", text.lower().replace("’", "'"))
    if not words or len(words) > 14:
        return "other"
    if any(w in _NO_WORDS for w in words):
        return "no" if len(words) <= 6 and all(w in _NO_WORDS | _FILLER for w in words) else "other"
    if "?" in text or not all(w in _YES_WORDS | _FILLER for w in words):
        return "other"
    phrase = " ".join(words)
    if any(w in _YES_WORDS for w in words) or any(p in phrase for p in _YES_PHRASES):
        return "yes"
    return "other"


_PREFERENCE = re.compile(
    r"\b(spicy|spice|mild|teekha|tikha|teekhi|hot|light|healthy|lunch|dinner|breakfast|snacks?|dessert|sweet|meetha|"
    r"cheap\w*|fast\w*|quick\w*|top rated|best rated|usual|menu|cuisine)\b"
)
_COMMAND = re.compile(
    r"\b(cart|track\w*|status|cancel\w*|remove|hatao|delete|where is|kahan|clear|checkout|preview|orders?\s+(?:history|status)|last order|previous order|repeat)\b"
)
_REFERENCE = re.compile(
    r"\b(make it|make that|same|another one|one more|ek aur|swap|replace|change|instead|less|more|add|double|it|that|"
    r"first|second|third|last one)\b"
)


def should_ask(
    text: str,
    catalog: Catalog,
    constraints: Constraints,
    *,
    cart_has_items: bool,
    answering_question: bool,
    has_options: bool,
) -> bool:
    """Ask when there is nothing concrete to act on, otherwise act.

    Concrete means a dish, ingredient, cuisine or restaurant, a stated limit or taste, a cart or order command, or a
    phrase like "make it two" that has something to refer to. An answer to our own question always counts, so the
    user is asked at most once.
    """
    lowered = text.lower()
    if answering_question or _COMMAND.search(lowered) or _PREFERENCE.search(lowered):
        return False
    if constraints.max_total or constraints.max_eta or constraints.allergens:
        return False
    if catalog.known_food_terms(lowered) or catalog.named_restaurant(lowered):
        return False
    return not (_REFERENCE.search(lowered) and (cart_has_items or has_options))
