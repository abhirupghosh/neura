"""neura-review shadow seam: the vendored review contract and its validation.

Neura stores review runs and findings produced by neura-review (our own code
review agent) without posting anything to GitHub yet. This package owns the
contract side: the vendored JSON schemas, the fingerprint recipe and the mapping
from a validated ``review.json`` to repository rows. Storage lives in
:mod:`neura.db.repositories.review_repo`, HTTP in :mod:`neura.server.api_reviews`.
"""
