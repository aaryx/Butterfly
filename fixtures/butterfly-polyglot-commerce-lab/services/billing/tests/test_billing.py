from services.billing.app.handlers import create_charge


def test_create_charge_contract() -> None:
    assert callable(create_charge)

