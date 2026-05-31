"""Shared Pydantic schema modules for ``/api/*`` route bundles.

Schemas that are scoped to one route module continue to live alongside
that module (e.g. ``api_telemetry.py``'s ``DeviceRegister`` /
``EventBatchUpload``). This package is for response/request shapes that
are intentionally shared across routes (e.g. the telemetry aggregate
endpoints all return the same ``AggResponse`` envelope regardless of
which CAGG they query — putting that shape in one file keeps the
TypeScript codegen target small and the contract obvious).
"""
