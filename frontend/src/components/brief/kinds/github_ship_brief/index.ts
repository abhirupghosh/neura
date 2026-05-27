/**
 * Barrel for the GitHubShipBrief renderers. Importing this file is the
 * side-effect that registers the three block triples
 * ``(github_ship_brief, 1, *)`` with the brief registry. The renderers
 * are also re-exported for callers that want to render a single block
 * outside the registry (tests, Storybook).
 */
export { ShipSummary } from "./ShipSummary";
export { PRCard } from "./PRCard";
export { AuthorTally } from "./AuthorTally";
