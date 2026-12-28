"""Register renderers, which change how evaltrack shows the values of one type.

Register from a `conftest.py`. See `evaltrack.views.register`, and
`evaltrack.views.blocks` for what a view is made of.

Experimental: the block format can change between releases.
"""

from evaltrack.core.views import Block as Block
from evaltrack.core.views import View as View
from evaltrack.core.views import register as register
from evaltrack.views import blocks as blocks

__all__ = ["Block", "View", "blocks", "register"]
