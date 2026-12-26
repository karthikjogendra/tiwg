"""Code-enforced confirmation gate for Genie (never trusts the LLM alone)."""

import re

_CONFIRM_PATTERNS = re.compile(
    r"^\s*(yes|yep|yeah|yup|confirm|confirmed|go ahead|place (?:it|the order|order)|ok(?:ay)?|sure|proceed|do it)(?:\s+please)?[.!]?\s*$",
    re.IGNORECASE,
)


def is_explicit_confirmation(text: str) -> bool:
    return bool(_CONFIRM_PATTERNS.match(text or ""))


def is_explicit_cancel(text: str) -> bool:
    return bool(re.match(r"^\s*(no|nope|cancel|stop|don't|do not|never mind)[.!]?\s*$", text or "", re.IGNORECASE))


def can_place_order_in_code(
    *,
    pending_confirmation_id: str | None,
    pending_preview_turn: int | None,
    current_user_turn: int,
    user_message: str,
    requested_confirmation_id: str | None,
) -> tuple[bool, str | None]:
    """Allow place_order only if a preview ran in an earlier turn AND this later user message confirms."""
    if not pending_confirmation_id or pending_preview_turn is None:
        return False, "No order preview has been shown yet. Show preview_order first and wait for the user's yes."
    if current_user_turn <= pending_preview_turn:
        return False, "Cannot place order in the same turn as preview_order. Wait for a later user message confirming."
    if not requested_confirmation_id or requested_confirmation_id != pending_confirmation_id:
        return False, "confirmation_id does not match the latest preview shown to the user."
    if not is_explicit_confirmation(user_message):
        return False, "User has not explicitly confirmed placing the order yet. Ask for a clear 'yes'."
    return True, None
