"""Pagination caps for the compliance API — single source of truth.

``ASSESSMENTS_MAX_LIMIT`` is a server-side guard on page size, not a "fetch
everything" knob: callers that need assessments for a set of AI systems pass
``?ai_system_id=…`` (repeatable) and page through with ``limit``/``offset``
(see the registry Systems table and the overview landing/task views).
"""

from __future__ import annotations

# Max number of assessments returnable in a single list request.
ASSESSMENTS_MAX_LIMIT = 500

# Default page size when the caller does not specify one.
ASSESSMENTS_DEFAULT_LIMIT = 100
