/**
 * Brief kind registration hub.
 *
 * Importing this module triggers the side-effect imports for every
 * shipped kind, which in turn calls ``registerBlock`` for each block
 * type. ``<Brief>`` imports this file so the registry is populated by
 * the time the first brief renders.
 *
 * Adding a new kind: import its barrel here. The kind module's
 * top-level ``registerBlock`` calls fire on import.
 */
import "./github_ship_brief";
import "./todo_daily_brief";
