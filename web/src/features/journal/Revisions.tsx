import type { AccountSessionDetail, JournalEntryView, RevisionDiff } from '@/api/generated/model'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Block } from '@/features/journal/Block'
import { diffRevisions, PATH_SEPARATOR, type Value } from '@/features/journal/revisionDiff'
import { formatDateTime, formatMoney, formatNumber, formatPercent } from '@/lib/format'

const MONEY = new Set(['equity', 'cash', 'value', 'commission', 'slippage_cost', 'equity_change'])
const FRACTIONS = new Set(['gross_exposure', 'net_exposure', 'weight', 'daily_return', 'total_return', 'target_weight', 'current_weight'])

/** A recorded value in the unit its field name implies. */
function format(field: string, value: Value): string {
  if (value === null) return '—'
  if (typeof value !== 'number') return String(value)
  const name = field.split(PATH_SEPARATOR).at(-1)!
  if (MONEY.has(name)) return formatMoney(value)
  // Four decimals: a small restatement must not look like no change.
  return FRACTIONS.has(name) ? formatPercent(value, 4) : formatNumber(value, 4)
}

/** Text columns first, then the old and the new figure. */
function ChangeTable({ label, columns, rows }: { label: string; columns: string[]; rows: string[][] }) {
  return (
    <Table aria-label={label}>
      <TableHeader>
        <TableRow>
          {columns.map((column, index) => (
            <TableHead key={column} className={index >= columns.length - 2 ? 'text-right' : undefined}>
              {column}
            </TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((row, r) => (
          <TableRow key={r}>
            {row.map((cell, index) => (
              <TableCell key={columns[index]} className={index >= columns.length - 2 ? 'num text-right' : 'whitespace-normal'}>
                {cell}
              </TableCell>
            ))}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

function Comparison({ diff, revisions }: { diff: RevisionDiff; revisions: JournalEntryView[] }) {
  const before = revisions.find((r) => r.revision === diff.from_revision)
  const after = revisions.find((r) => r.revision === diff.to_revision)
  if (!before || !after) return null
  const changes = diffRevisions(before, after)
  const title = `Revision ${diff.from_revision} to ${diff.to_revision}`
  return (
    <div className="space-y-1">
      <h4 className="font-medium">{title}</h4>
      <p className="num text-muted-foreground">
        Equity {formatMoney(diff.equity_before)} to {formatMoney(diff.equity_after)}
        {before.snapshot_hash !== after.snapshot_hash && ' · the saved engine state (snapshot) changed'}
      </p>
      {changes.length === 0 ? (
        <p className="text-muted-foreground">No recorded field differs.</p>
      ) : (
        <ChangeTable label={title} columns={['Field', 'Before', 'After']} rows={changes.map((c) => [c.field, format(c.field, c.before), format(c.field, c.after)])} />
      )}
    </div>
  )
}

/** The revisions of one account-day, what differs between them, and where stored data has moved since. */
export function Revisions({ account }: { account: AccountSessionDetail }) {
  const { all_revisions: revisions, diffs, data_changes: dataChanges } = account
  const barChanges = diffs.flatMap((diff) =>
    diff.bar_changes.map((c) => [`${diff.from_revision} to ${diff.to_revision}`, c.symbol, c.field, formatNumber(c.old, 4), formatNumber(c.new, 4)]),
  )
  return (
    <>
      <Block title="Revisions">
        <ul className="divide-y rounded-lg border">
          {revisions.map((r) => (
            <li key={r.revision} className="px-3 py-2">
              <p className="num">
                Revision {r.revision} · {r.kind} · recorded {formatDateTime(r.created_at)} · equity {formatMoney(r.equity.equity)}
              </p>
              {r.data_revision_note && <p className="text-muted-foreground">{r.data_revision_note}</p>}
            </li>
          ))}
        </ul>
        {diffs.length === 0 && <p className="text-muted-foreground">Only one revision: this session has not been recomputed.</p>}
        {diffs.map((diff) => (
          <Comparison key={diff.to_revision} diff={diff} revisions={revisions} />
        ))}
      </Block>
      <Block title="Bar values changed between revisions">
        {barChanges.length === 0 ? (
          <p className="text-muted-foreground">No bar value differs between revisions.</p>
        ) : (
          <ChangeTable label="Bar values changed between revisions" columns={['Revisions', 'Symbol', 'Field', 'Before', 'After']} rows={barChanges} />
        )}
      </Block>
      <Block title="Journal bars against the bars stored now">
        {dataChanges.length === 0 ? (
          <p className="text-muted-foreground">The stored bars still match the current revision.</p>
        ) : (
          <ChangeTable
            label="Journal bars against the bars stored now"
            columns={['Symbol', 'Field', 'Journaled', 'Stored now']}
            rows={dataChanges.map((c) => [c.symbol, c.field, formatNumber(c.old, 4), formatNumber(c.new, 4)])}
          />
        )}
      </Block>
    </>
  )
}
