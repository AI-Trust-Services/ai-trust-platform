"""Pagination caps for the compliance API — single source of truth.

The compliance backend owns the max page size for the assessments list. Two
frontends fetch "all" assessments in one request to derive per-system state
client-side (registry Systems grid, overview dashboard) and MUST mirror this
value:

- ai-system-registry/frontend/src/api/client.ts  (ASSESSMENTS_FETCH_LIMIT)
- overview/frontend/src/api/client.ts             (ASSESSMENTS_FETCH_LIMIT)

CEILING WARNING: those "fetch-all" views have no real pagination. Once the
platform holds more than ASSESSMENTS_MAX_LIMIT assessments, they silently see
only the first page and show wrong/missing per-system state. The real fix is
server-side aggregation (see follow-up issue); raising this number only moves
the ceiling. This is NOT the same 500 as the audit event cap in
audit/backend/app/routers/events.py — those are unrelated domains that happen
to share a value; do not couple them.
"""

from __future__ import annotations

# Max number of assessments returnable in a single list request.
ASSESSMENTS_MAX_LIMIT = 500

# Default page size when the caller does not specify one.
ASSESSMENTS_DEFAULT_LIMIT = 100
