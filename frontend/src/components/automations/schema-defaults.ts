import type { JSONSchema, JSONSchemaProperty } from "@/types/automations";

function defaultValueFor(prop: JSONSchemaProperty): unknown {
  if (prop.default !== undefined) return prop.default;
  const t = Array.isArray(prop.type) ? prop.type[0] : prop.type;
  switch (t) {
    case "integer":
    case "number":
      return prop.minimum ?? 0;
    case "boolean":
      return false;
    case "array":
      return [];
    case "object":
      return {};
    case "string":
    default:
      return prop.enum ? prop.enum[0] : "";
  }
}

export function defaultInputsFromSchema(schema: JSONSchema): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  if (!schema.properties) return out;
  for (const [key, prop] of Object.entries(schema.properties)) {
    out[key] = defaultValueFor(prop);
  }
  return out;
}
