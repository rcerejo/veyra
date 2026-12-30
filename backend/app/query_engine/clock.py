"""The one place that says what day it is."""
from datetime import date

from app.core.config import get_settings


def today():
    """VEYRA_TODAY, for data that ends in the past and for repeatable tests, or the real date."""
    return get_settings().today or date.today()
