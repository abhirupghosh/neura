import { ENTITY_DISPLAY, type EntityKey, getAnchorId } from "./entity-map";

export interface TocEntry {
  sectionNumber: string;
  tableName: EntityKey;
  display: string;
  anchorId: string;
}

/**
 * Derive the ordered TOC list from `schema-docs.json`.
 * Sort by section number tuple so `5` < `5.1` < `15`.
 */
export function buildTocEntries(
  tables: Record<string, { table_name: string; section_number: string }>,
): TocEntry[] {
  const entries: TocEntry[] = [];
  for (const t of Object.values(tables)) {
    if (!(t.table_name in ENTITY_DISPLAY)) continue;
    entries.push({
      sectionNumber: t.section_number,
      tableName: t.table_name as EntityKey,
      display: ENTITY_DISPLAY[t.table_name as EntityKey],
      anchorId: getAnchorId(t.table_name),
    });
  }

  entries.sort((a, b) => {
    const ap = a.sectionNumber.split(".").map(Number);
    const bp = b.sectionNumber.split(".").map(Number);
    for (let i = 0; i < Math.max(ap.length, bp.length); i++) {
      const av = ap[i] ?? 0;
      const bv = bp[i] ?? 0;
      if (av !== bv) return av - bv;
    }
    return 0;
  });

  return entries;
}
