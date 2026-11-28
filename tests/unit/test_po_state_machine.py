import pytest

from app.core.exceptions import InvalidStateTransitionError
from app.models.enums import PurchaseOrderStatus as S
from app.services.purchase_order_service import ALLOWED_TRANSITIONS, ensure_transition

VALID = [
    (S.DRAFT, S.SUBMITTED),
    (S.DRAFT, S.CANCELLED),
    (S.SUBMITTED, S.APPROVED),
    (S.SUBMITTED, S.REJECTED),
    (S.SUBMITTED, S.CANCELLED),
    (S.APPROVED, S.PARTIALLY_RECEIVED),
    (S.APPROVED, S.RECEIVED),
    (S.APPROVED, S.CANCELLED),
    (S.PARTIALLY_RECEIVED, S.PARTIALLY_RECEIVED),
    (S.PARTIALLY_RECEIVED, S.RECEIVED),
]

INVALID = [
    (S.DRAFT, S.APPROVED),
    (S.DRAFT, S.RECEIVED),
    (S.SUBMITTED, S.RECEIVED),
    (S.APPROVED, S.SUBMITTED),
    (S.PARTIALLY_RECEIVED, S.CANCELLED),
    (S.RECEIVED, S.CANCELLED),
    (S.REJECTED, S.APPROVED),
    (S.CANCELLED, S.SUBMITTED),
]


@pytest.mark.parametrize(("current", "target"), VALID)
def test_valid_transitions(current: S, target: S) -> None:
    ensure_transition(current, target)


@pytest.mark.parametrize(("current", "target"), INVALID)
def test_invalid_transitions(current: S, target: S) -> None:
    with pytest.raises(InvalidStateTransitionError):
        ensure_transition(current, target)


def test_every_status_has_an_entry_and_terminal_states_are_final() -> None:
    assert set(ALLOWED_TRANSITIONS) == set(S)
    for terminal in (S.RECEIVED, S.REJECTED, S.CANCELLED):
        assert ALLOWED_TRANSITIONS[terminal] == frozenset()
