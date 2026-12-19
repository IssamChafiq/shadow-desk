/**
 * JSON Schema (as Pydantic v2 emits it) -> form field specs and a zod validator.
 *
 * Strategy parameters and the execution model are Pydantic models; the API
 * serves their JSON Schema and the forms are generated from it, so
 * adding a parameter to a strategy needs no front-end change. The server stays
 * the authority: its 422 errors are mapped back onto these fields.
 */
import { z } from 'zod'

export type JsonSchema = Record<string, unknown>

export type FieldKind = 'integer' | 'number' | 'boolean' | 'enum' | 'string' | 'unsupported'

export interface FieldSpec {
  name: string
  label: string
  description?: string
  kind: FieldKind
  /** Values when ``kind`` is ``enum``. */
  options: string[]
  minimum?: number
  maximum?: number
  exclusiveMinimum?: number
  exclusiveMaximum?: number
  /** ``anyOf: [T, null]``: the field may be left empty. */
  nullable: boolean
  default?: unknown
}

const isObject = (v: unknown): v is JsonSchema => typeof v === 'object' && v !== null && !Array.isArray(v)

function resolveRef(node: JsonSchema, root: JsonSchema): JsonSchema {
  const ref = node.$ref
  if (typeof ref !== 'string' || !ref.startsWith('#/$defs/')) return node
  const defs = isObject(root.$defs) ? root.$defs : {}
  const target = defs[ref.slice('#/$defs/'.length)]
  return isObject(target) ? { ...target, ...node, $ref: undefined } : node
}

/** "commission_bps" -> "Commission bps" when the schema has no title. */
function humanize(name: string): string {
  const text = name.replace(/_/g, ' ')
  return text.charAt(0).toUpperCase() + text.slice(1)
}

function numberOrUndefined(v: unknown): number | undefined {
  return typeof v === 'number' ? v : undefined
}

export function fieldSpecs(schema: JsonSchema): FieldSpec[] {
  const properties = isObject(schema.properties) ? schema.properties : {}
  return Object.entries(properties).map(([name, raw]) => {
    let node = resolveRef(isObject(raw) ? raw : {}, schema)
    let nullable = false
    if (Array.isArray(node.anyOf)) {
      const variants = node.anyOf.filter(isObject).map((v) => resolveRef(v, schema))
      const nonNull = variants.filter((v) => v.type !== 'null')
      nullable = nonNull.length < variants.length
      if (nonNull.length === 1) node = { ...nonNull[0], ...node, anyOf: undefined }
    }
    let kind: FieldKind = 'unsupported'
    let options: string[] = []
    if (Array.isArray(node.enum) && node.enum.every((v) => typeof v === 'string')) {
      kind = 'enum'
      options = node.enum as string[]
    } else if (node.type === 'integer' || node.type === 'number' || node.type === 'boolean' || node.type === 'string') {
      kind = node.type
    }
    const title = typeof (isObject(raw) ? raw.title : undefined) === 'string' ? (raw as JsonSchema).title : node.title
    // A $ref'd enum carries its type's title ("FillTiming"); prefer the field name then.
    const label = typeof title === 'string' && !/^[A-Z][a-zA-Z]+$/.test(title) ? title : humanize(name)
    const rawDescription = isObject(raw) && typeof raw.description === 'string' ? raw.description : undefined
    return {
      name,
      label,
      description: rawDescription ?? (kind !== 'enum' && typeof node.description === 'string' ? node.description : undefined),
      kind,
      options,
      minimum: numberOrUndefined(node.minimum),
      maximum: numberOrUndefined(node.maximum),
      exclusiveMinimum: numberOrUndefined(node.exclusiveMinimum),
      exclusiveMaximum: numberOrUndefined(node.exclusiveMaximum),
      nullable,
      default: isObject(raw) ? raw.default : undefined,
    }
  })
}

/** Default values of every field (``null`` for an optional field without one). */
export function defaultValues(specs: FieldSpec[]): Record<string, unknown> {
  return Object.fromEntries(specs.map((s) => [s.name, s.default ?? (s.kind === 'boolean' ? false : null)]))
}

function numberSchema(spec: FieldSpec): z.ZodType {
  let n = z.number({ error: 'Enter a number' })
  if (spec.kind === 'integer') n = n.int({ error: 'Enter a whole number' })
  if (spec.minimum !== undefined) n = n.min(spec.minimum, { error: `Must be at least ${spec.minimum}` })
  if (spec.maximum !== undefined) n = n.max(spec.maximum, { error: `Must be at most ${spec.maximum}` })
  if (spec.exclusiveMinimum !== undefined) n = n.gt(spec.exclusiveMinimum, { error: `Must be above ${spec.exclusiveMinimum}` })
  if (spec.exclusiveMaximum !== undefined) n = n.lt(spec.exclusiveMaximum, { error: `Must be below ${spec.exclusiveMaximum}` })
  // Empty number inputs give NaN: required fields reject it, optional ones read it as null.
  if (spec.nullable) return z.preprocess((v) => (typeof v === 'number' && Number.isNaN(v) ? null : v), n.nullable())
  return n
}

/** A zod object validating values for ``specs``. Unsupported fields pass through untouched. */
export function zodFor(specs: FieldSpec[]): z.ZodObject {
  const shape: Record<string, z.ZodType> = {}
  for (const spec of specs) {
    let field: z.ZodType
    switch (spec.kind) {
      case 'integer':
      case 'number':
        field = numberSchema(spec)
        break
      case 'boolean':
        field = z.boolean()
        break
      case 'enum':
        field = z.enum(spec.options as [string, ...string[]])
        break
      case 'string':
        field = spec.nullable ? z.string().nullable() : z.string()
        break
      default:
        field = z.unknown()
    }
    shape[spec.name] = field
  }
  return z.object(shape)
}

/** Bounds as help text: "2 – 250". */
export function boundsText(spec: FieldSpec): string | undefined {
  const low = spec.minimum ?? spec.exclusiveMinimum
  const high = spec.maximum ?? spec.exclusiveMaximum
  if (low === undefined && high === undefined) return undefined
  const lo = low === undefined ? '' : `${spec.exclusiveMinimum !== undefined ? '>' : ''}${low}`
  const hi = high === undefined ? '' : `${spec.exclusiveMaximum !== undefined ? '<' : ''}${high}`
  if (lo && hi) return `${lo} – ${hi}`
  return lo ? `≥ ${lo}` : `≤ ${hi}`
}
