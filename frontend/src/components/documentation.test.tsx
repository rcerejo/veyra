import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import type { DashboardRole, DatasetContext, RowFilter, SchemaTable } from '../types/api'
import { DateDefaults, DocumentationPanel } from './Documentation'
import { DashboardData } from './DashboardData'
import { MetricProblem } from './MetricProblem'
import { RowFilters } from './RowFilters'
import { startingMapping, withMapping } from './mappingDraft'
import { documentationTemplate, mergeDocumentation, parseCsv, withNote } from './documentationFile'

const column = (name: string) => ({ name, data_type: 'TEXT', nullable: true, primary_key: false })
const tables: SchemaTable[] = [{ name: 'sales', columns: [column('gmv'), column('seg3')], foreign_keys: [], sample_values: {} }]
const context: DatasetContext = { database: 'uploads/shop.db', fingerprint: 'f', version: 0, stale: false, terms: [], notes: [], dates: [], mappings: [], roles: [], date_choices: [{ table: 'sales', columns: ['created_at', 'paid_at'] }],
  database_notes: [{ table: 'sales', column: 'gmv', text: 'Turnover, "gross"' }], review: [{ table: 'sales', column: 'seg3', reason: 'Unclear.' }], metrics: [], dimensions: [], segments: [] }

describe('dashboard tables', () => {
  const role: DashboardRole = { role: 'users', label: 'Users', used_for: 'Retention', status: 'missing', suggestion: { table: 'sales', columns: { user_id: 'gmv' } }, fields: [{ name: 'user_id', label: 'User ID', required: true, used_for: '' }] }
  const filter: RowFilter = { column: 'seg3', keep: 'except', values: [null, 'x'] }
  it('opens with a guess that is marked as one, until a choice is saved', () => {
    expect(startingMapping(role, context)).toEqual({ table: 'sales', columns: { user_id: 'gmv' }, filters: [], guessed: true })
    const saved = withMapping(withMapping(context, { role: 'users', table: 'a', columns: {}, filters: [] }), { role: 'users', table: 'sales', columns: { user_id: 'seg3' }, filters: [filter] })
    expect(saved.mappings).toEqual([{ role: 'users', table: 'sales', columns: { user_id: 'seg3' }, filters: [filter] }])
    expect(startingMapping(role, saved)).toMatchObject({ columns: { user_id: 'seg3' }, filters: [filter], guessed: false })
  })
  it('does not call an automatic match a guess, and offers filters for it', () => {
    const found: DashboardRole = { ...role, status: 'found' }
    expect(startingMapping(found, context).guessed).toBe(false)
    const html = renderToStaticMarkup(<RowFilters table={tables[0]} people filters={[filter]} onChange={() => undefined}/>)
    expect(html).toContain('Leave out rows where')
    expect(html).toContain('left out too')
  })
  it('shows what is missing and links errors to the place that fixes them', () => {
    expect(renderToStaticMarkup(<DashboardData tables={tables} context={{ ...context, roles: [role] }} busy={false} onSave={async () => true}/>)).toContain('Not found yet')
    expect(renderToStaticMarkup(<MetricProblem message="Choose it in Schema Explorer, under Dashboard data."/>)).toContain('#schema-explorer')
    expect(renderToStaticMarkup(<MetricProblem message="Too slow"/>)).not.toContain('href')
  })
})

describe('documentation files', () => {
  it('round-trips the template without inventing changes', () => {
    const template = documentationTemplate(tables, context)
    expect(parseCsv(template)).toEqual([['table', 'column', 'description', 'also_called'], ['sales', '', '', ''], ['sales', 'gmv', 'Turnover, "gross"', ''], ['sales', 'seg3', '', '']])
    expect(mergeDocumentation(template, tables, context)).toMatchObject({ described: 0, named: 0 })
  })
  it('adds descriptions and names, whatever the separator, case or line endings', () => {
    const merged = mergeDocumentation('\uFEFFTable;Column;Description;Also called\r\nSALES;Seg3;"Segment; a\nto c";group|cohort\r\nsales;;One checkout;', tables, context)
    expect(merged.context.notes).toEqual([{ table: 'sales', column: 'seg3', text: 'Segment; a\nto c' }, { table: 'sales', column: null, text: 'One checkout' }])
    expect(merged.context.terms.map(term => term.phrase)).toEqual(['group', 'cohort'])
  })
  it('keeps existing text when a cell is blank and rejects unknown names entirely', () => {
    const noted = withNote(context, 'sales', 'seg3', 'Kept')
    expect(mergeDocumentation('table,column,description\nsales,seg3,', tables, noted).context.notes).toEqual(noted.notes)
    expect(() => mergeDocumentation('table,column,description\nsales,seg3,ok\nsales,nope,x', tables, context)).toThrow('sales.nope')
    expect(() => mergeDocumentation(`table,column,description\nsales,seg3,${'x'.repeat(501)}`, tables, context)).toThrow('over 500')
    expect(() => mergeDocumentation('table,column,also_called\nsales,seg3,a.b', tables, context)).toThrow('“a.b”')
    expect(() => mergeDocumentation('a,b\n1,2', tables, context)).toThrow('headings')
    expect(() => parseCsv('table,"open')).toThrow('never closed')
  })
  it('stores formula-like text safely for spreadsheets', () => {
    const noted = withNote(context, 'sales', 'seg3', '=1+1')
    const template = documentationTemplate(tables, noted)
    expect(template).toContain("'=1+1")
    expect(mergeDocumentation(template, tables, noted).described).toBe(0)
  })
  it('offers one default date per table and leaves it unset until chosen', () => {
    const show = (value: DatasetContext) => renderToStaticMarkup(<DateDefaults context={value} busy={false} onSave={async () => true}/>)
    expect(show(context)).toContain('<option value="" selected="">Ask me each time</option>')
    expect(show({ ...context, dates: [{ table: 'sales', column: 'paid_at' }] })).toContain('<option value="paid_at" selected="">paid_at</option>')
    expect(show({ ...context, date_choices: [] })).toBe('')
  })
  it('lists unclear columns with a way to describe them', () => {
    const html = renderToStaticMarkup(<DocumentationPanel tables={tables} context={context} busy={false} onSave={async () => true}/>)
    expect(html).toContain('1 column needs')
    expect(html).toContain('Add description for sales.seg3')
  })
})
