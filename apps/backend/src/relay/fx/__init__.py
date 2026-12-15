"""Financial reference-rate conversion.

Conversion is a backend service. The query compiler and executor keep returning
source amounts and currencies. This package supplies validated Frankfurter
reference rates to deterministic Decimal arithmetic.

Frankfurter rates are ECB reference rates, not settlement or accounting rates.
"""

from relay.fx.codes import ISO_4217, minor_units, normalize_currency
from relay.fx.convert import ConversionMode, convert_amount
from relay.fx.errors import FxError
from relay.fx.provider import FrankfurterProvider, FxProvider, RateQuote

MAX_LOOKBACK_DAYS = 7
RATE_TYPE_REFERENCE = "reference"
PROVIDER_FRANKFURTER = "frankfurter"
ROUNDING_POLICY = "half_up"

__all__ = [
    "ISO_4217",
    "MAX_LOOKBACK_DAYS",
    "PROVIDER_FRANKFURTER",
    "RATE_TYPE_REFERENCE",
    "ROUNDING_POLICY",
    "ConversionMode",
    "FrankfurterProvider",
    "FxError",
    "FxProvider",
    "RateQuote",
    "convert_amount",
    "minor_units",
    "normalize_currency",
]
