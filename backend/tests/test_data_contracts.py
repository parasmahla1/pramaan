from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.schemas.common import SourceLocation
from app.schemas.conversations import ConversationRead
from app.schemas.facts import FactValue


@pytest.mark.parametrize("fields", [
    {"value_type": "range", "numeric_min": "2", "numeric_max": "1"},
    {"value_type": "numeric", "numeric_value": "Infinity"},
    {"value_type": "unknown", "numeric_value": "0"},
    {"value_type": "text", "text_value": "Fixture", "effective_from": "2030-02-01", "effective_until": "2030-01-01"},
])
def test_invalid_fact_value_contract(fields):
    with pytest.raises(ValidationError):
        FactValue.model_validate(fields)


def test_contract_round_trips_zero_and_validates_locations_and_utc():
    assert FactValue(value_type="numeric", numeric_value="0").numeric_value == Decimal(0)
    with pytest.raises(ValidationError):
        SourceLocation(start_offset=3)
    fields = {
        "id": "344f67bf-4d64-4bb1-bbe2-44277012c3e7",
        "language": "en", "status": "active", "updated_at": "2030-01-01T00:00:00Z",
        "expires_at": None,
    }
    with pytest.raises(ValidationError):
        ConversationRead.model_validate({**fields, "created_at": "2030-01-01T05:30:00"})
    model = ConversationRead.model_validate({**fields, "created_at": "2030-01-01T05:30:00+05:30"})
    assert model.created_at.isoformat() == "2030-01-01T00:00:00+00:00"
