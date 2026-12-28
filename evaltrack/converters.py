"""Register converters, which change how evaltrack stores the values of one type.

Register from a `conftest.py`. See `evaltrack.converters.register`.
"""

from evaltrack.core.converters import Converted as Converted
from evaltrack.core.converters import register as register

__all__ = ["Converted", "register"]
