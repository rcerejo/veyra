import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import type { DatasetContext, SchemaTable } from '../types/api'
import { Readings, TeachWord } from './Vocabulary'
import { buildTerm, describeTerm, withTerm } from './vocabularyTerms'

const column = (name: string) => ({ name, data_type: 'TEXT', nullable: true, primary_key: false })
const tables: SchemaTable[] = [{ name: 'odd:name', columns: [column('a.b'), column('tier')], foreign_keys: [], sample_values: { tier: ['gold'] } }]
const context: DatasetContext = { database: 'x.db', fingerprint: 'f', version: 1, stale: false, terms: [], notes: [], dates: [], mappings: [], roles: [], date_choices: [], database_notes: [], review: [], metrics: [], dimensions: [], segments: [] }

describe('workspace vocabulary', () => {
  it('builds table, column and value terms, whatever characters names contain', () => {
    expect(buildTerm(tables, ' shoppers ', '0', 'ignored')).toEqual({ phrase: 'shoppers', table: 'odd:name', column: null, value: null })
    expect(buildTerm(tables, 'dots', '0:0', '')).toEqual({ phrase: 'dots', table: 'odd:name', column: 'a.b', value: null })
    expect(describeTerm(buildTerm(tables, 'vip', '0:1', 'gold')!)).toBe('odd:name.tier = gold')
    expect(buildTerm(tables, 'vip', '', '')).toBeNull()
    expect(buildTerm(tables, ' ', '0', '')).toBeNull()
  })
  it('does not re-approve words paused by a schema change', () => {
    const term = buildTerm(tables, 'vip', '0', '')!
    expect(withTerm(context, term).terms).toEqual([term])
    expect(() => withTerm({ ...context, stale: true }, term)).toThrow('Review them')
  })
  it('shows how words were read and what was not found', () => {
    expect(renderToStaticMarkup(<Readings items={[{ phrase: 'clients', meaning: 'the customers table', source: 'built_in' }]}/>)).toContain('Veyra’s reading')
    expect(renderToStaticMarkup(<Readings items={[]}/>)).toBe('')
    expect(renderToStaticMarkup(<TeachWord words={['shoppers']} tables={tables} onSaved={() => {}}/>)).toContain('“shoppers”')
  })
})
