/**
 * Re-export of the shared `MobileRowCard`. Lives under graph/mobile/
 * (and table/mobile/) so each lens can import the shared card from a
 * predictable path co-located with its mobile list. The implementation
 * is defined once in `@/components/design-system/mobile/mobile-row-card`.
 *
 * Phase 16, NEURA-529.
 */
export {
  MobileRowCard,
  type MobileRowCardField,
} from "@/components/design-system/mobile/mobile-row-card";
