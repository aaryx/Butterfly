"""Application configuration.

Values here are placeholders for a local lab; no real credentials exist.
"""


class Settings:
    """Runtime settings loaded in one place."""

    def __init__(self) -> None:
        self.PAYMENT_API_KEY = "lab-placeholder-key"
        self.DATABASE_URL = "sqlite:///commerce.db"
        self.CHECKOUT_CURRENCY_CODE = "USD"
        self.INVENTORY_PLUGIN = "app.services.inventory"


settings = Settings()
