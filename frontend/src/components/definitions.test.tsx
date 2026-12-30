import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import type { DatasetContext, SchemaTable } from '../types/api'
import { DefinitionsPanel } from './Definitions'
import { buildMetric, describeMetric, emptyDraft, readDefinitions } from './definitionDraft'

const tables: SchemaTable[] = [{ name: 'orders', columns: ['total', 'status', 'placed_on'].map(name => ({ name, data_type: 'TEXT', nullable: true, primary_key: false })), foreign_keys: [], sample_values: {} }]
const context: DatasetContext = { database: 'x.db', fingerprint: 'f', version: 1, stale: false, terms: [], notes: [], dates: [], mappings: [], roles: [], date_choices: [], database_notes: [], review: [], metrics: [], dimensions: [], segments: [] }
const draft = { ...emptyDraft, name: ' Net sales ', table: 'orders', column: 'total', date: 'placed_on', called: 'sales, turnover ,', skipColumn: 'status', skipValues: 'cancelled' }

describe('business definitions', () => {
  it('turns the form into one definition, and waits until it is complete', () => {
    expect(buildMetric(draft, tables, ['net_sales'])).toEqual({ id: 'net_sales_2', name: 'Net sales', kind: 'sum', table: 'orders', column: 'total', date: 'placed_on', also_called: ['sales', 'turnover'],
      only: [{ table: 'orders', column: 'status', keep: 'except', values: ['cancelled'] }], description: 'Orders.total added up, without status = cancelled, dated by placed_on.' })
    expect(buildMetric({ ...draft, column: '' }, tables, [])).toBeNull()
    expect(buildMetric({ ...draft, skipValues: '' }, tables, [])).toBeNull()
    expect(buildMetric({ ...draft, calculation: 'count', column: '' }, tables, [])).toMatchObject({ kind: 'count' })
  })
  it('explains a rate by the names of its parts', () => {
    const all = [{ id: 'a', name: 'Refunds', kind: 'count', table: 'r' }, { id: 'b', name: 'Orders', kind: 'count', table: 'o' }]
    expect(describeMetric({ id: 'c', name: 'Refund rate', kind: 'ratio', of: 'a', by: 'b' }, all)).toBe('Refunds divided by orders.')
    expect(describeMetric({ id: 'd', name: 'Activation', kind: 'elapsed', table: 'orders', column: 'placed_on', date: 'customers.joined_on', first: true }, [])).toBe('Average days from customers.joined_on to the first orders.placed_on.')
    expect(describeMetric({ id: 'd', name: 'Gap', kind: 'elapsed', table: 'orders', column: 'placed_on', date: 'orders.placed_on', start: 'customers', first: true, pick: 'next', summary: 'median' }, [])).toBe('Median days from orders.placed_on to the next orders.placed_on.')
  })
  it('refuses files that hold something else', () => {
    expect(readDefinitions('{"metrics":[{"id":"a"}]}', context).metrics).toHaveLength(1)
    expect(() => readDefinitions('[]', context)).toThrow('metrics')
    expect(() => readDefinitions('{"rows":1}', context)).toThrow('metrics')
    expect(() => readDefinitions('nope', context)).toThrow('valid JSON')
  })
  it('lists what is defined', () => {
    const html = renderToStaticMarkup(<DefinitionsPanel tables={tables} context={{ ...context, metrics: [buildMetric(draft, tables, [])!] }} busy={false} onSave={async () => true}/>)
    expect(html).toContain('without status = cancelled')
    expect(html).toContain('Also called: sales, turnover')
  })
})
