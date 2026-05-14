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
