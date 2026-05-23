# Design-system MCP — Health TODOs

A short list of operational follow-ups that are not blockers for the MCP
write surface but should land before the surface gets heavy use.

## Materialized view refresh (post-write eventual consistency)

The MCP `create_*` and `add_*` tools write to the base tables (`components`,
`sections`, etc.) but DO NOT refresh the denormalized `*_full` materialized
views in-line. Reads via `get_<kind>(slug)` see new rows immediately
(they hit the base tables); reads via `list_<kind>` go through the
materialized view and lag until the next refresh.

**Need:** a cron-driven background task that runs

```sql
REFRESH MATERIALIZED VIEW CONCURRENTLY component_full;
REFRESH MATERIALIZED VIEW CONCURRENTLY section_full;
REFRESH MATERIALIZED VIEW CONCURRENTLY screen_full;
REFRESH MATERIALIZED VIEW CONCURRENTLY page_full;
REFRESH MATERIALIZED VIEW CONCURRENTLY flow_full;
```

every ~5 minutes (or after a burst of writes is detected). The
`CONCURRENTLY` form lets reads continue during the refresh; it's a
unique-index requirement on each view (`mv.{table_name}_pkey`).

**Why not in-line:** REFRESH MATERIALIZED VIEW CONCURRENTLY takes a
ROW EXCLUSIVE lock on the underlying table and acquires an AccessShareLock
on the view itself for the duration; serializing every MCP write on it
would crater write throughput during the seeding phase. The right
trade-off is "write returns fast, view lags by minutes".

## Position renumbering for link tables

The link-table `add_*` tools enforce dense, append-only positions.
There's no `move_*` tool yet — repositioning a section inside a screen,
or a component inside a section, isn't expressible through MCP today.
That's deliberate (moves require approval workflow + revision diff
semantics), but it means an agent that puts a row at position 5 by
mistake can't fix it without DB access.

**Need:** an `update_*_position(slug_or_id, new_position)` tool — or an
explicit `move_*` API — once the approval workflow lands.

## Audit row pruning

Every MCP create writes a `revisions` row with the full create payload.
At the current scale (low thousands of rows) this is fine. Once the
table grows past ~100k revisions we should prune drafts that never got
promoted, or move them to a `revisions_archive` table.

## Smoke probes from the 2026-05-14 Pepper seed run

Three throw-away flow drafts were left in production by the initial
Pepper hero-flows seed run. The MCP write surface has no delete tool;
they're status=`draft` so they don't appear in the default
(approved-only) `list_flows` view. Non-urgent.

| slug                       | note                                          |
|----------------------------|-----------------------------------------------|
| `smoke-test-seed-probe`    | Failed insert (NOT-NULL user_persona).        |
| `smoke-test-seed-probe-2`  | Failed insert (NOT-NULL surface).             |
| `smoke-test-seed-probe-3`  | Succeeded — confirmed write auth before seed. |

To clean up (operator with psql access to design-system Postgres):

```sql
DELETE FROM flows WHERE slug LIKE 'smoke-test-seed-probe%';
DELETE FROM revisions WHERE target_kind = 'flow'
  AND payload->>'slug' LIKE 'smoke-test-seed-probe%';
```

See `.context/seed-pepper-flows/README.md` in the seed-run workspace
for the full Pepper-seed deliverable.
