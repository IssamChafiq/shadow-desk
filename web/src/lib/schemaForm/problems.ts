import type { ProblemDetail } from '@/api/generated/model'

export interface MappedProblem {
  /** Dotted form paths ("params.fast", "execution.gross_cap", "start") -> message. */
  fields: Record<string, string>
  /** Messages that belong to no single field. */
  form: string[]
}

/**
 * Map RFC 9457 validation errors (``loc = ["body", ...path]``) onto form paths.
 *
 * ``isField`` says which paths the form shows an input for; any other error is
 * kept as a form-level message, so no server message is ever lost.
 */
export function mapProblem(problem: ProblemDetail, isField: (path: string) => boolean): MappedProblem {
  const fields: Record<string, string> = {}
  const form: string[] = []
  for (const error of problem.errors ?? []) {
    const path = error.loc.slice(error.loc[0] === 'body' ? 1 : 0).map(String).join('.')
    const message = error.msg.replace(/^Value error, /, '')
    if (path && isField(path)) fields[path] ??= message
    else form.push(path ? `${path}: ${message}` : message)
  }
  if (!problem.errors?.length) form.push(problem.detail ?? problem.title ?? 'The request failed.')
  return { fields, form }
}
