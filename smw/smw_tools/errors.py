"""The one exception every refusal in this package derives from.

A command line that catches it reports the refusal in a sentence and exits;
anything else is a defect and keeps its traceback. Each module's own error
class stays what its callers catch -- an :class:`~smw_tools.asar.AsarError` is
still a ``RuntimeError``, a :class:`~smw_tools.bases.BaseError` still a
``ValueError`` -- and derives from this as well, so a caller that wants "any
refusal this package makes" has one name for it.
"""

from __future__ import annotations


class SmwToolsError(Exception):
    """Something this package was asked for and refused, with a reason."""
