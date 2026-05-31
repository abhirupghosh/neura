"""Alembic migration tree for the telemetry Timescale database (NEURA-646).

Kept entirely separate from the main ``neura.db.migrations`` tree — each
tree has its own ``alembic_version`` row inside its own database. The
main tree drives ``DATABASE_URL`` (the primary Neura Postgres); this
tree drives ``TELEMETRY_DATABASE_URL`` (the Timescale instance hosting
``telemetry_devices`` / ``telemetry_sessions`` / ``telemetry_events``).
"""
