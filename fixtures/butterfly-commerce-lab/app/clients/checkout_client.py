"""Clients used by scheduled jobs to call the checkout API."""
from __future__ import annotations

import requests

BASE_URL = "https://commerce.internal"


def submit_checkout(payload):
    """Literal URL: the analyser can match this to a declared operation."""
    response = requests.post("https://commerce.internal/checkout", json=payload)
    response.raise_for_status()
    return response.json()


def submit_checkout_dynamic(payload):
    """Composed URL: the target cannot be confirmed statically."""
    response = requests.post(f"{BASE_URL}/checkout", json=payload)
    response.raise_for_status()
    return response.json()
