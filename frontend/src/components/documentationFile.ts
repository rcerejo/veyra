import type { ContextTerm, DatasetContext, SchemaTable } from '../types/api'

const HEADER = ['table', 'column', 'description', 'also_called']
export const MAX_FILE_BYTES = 900 * 1024

function cell(value: string) {
  // Spreadsheets run cells that start like a formula, so those are stored as text.
  const safe = /^[=+\-@\t\r]/.test(value) ? `'${value}` : value
  return /[",\r\n]/.test(safe) ? `"${safe.replaceAll('"', '""')}"` : safe
}

/** One row per table and column, with whatever is already documented filled in. */
export function documentationTemplate(tables: SchemaTable[], context: DatasetContext) {
  const rows = tables.flatMap(table => [null, ...table.columns.map(column => column.name)].map(column => {
    const same = (item: { table: string; column: string | null }) => item.table === table.name && item.column === column
    const text = (context.notes.find(same) ?? context.database_notes.find(same))?.text ?? ''
    const names = context.terms.filter(term => same(term) && term.value === null).map(term => term.phrase)
    return [table.name, column ?? '', text, names.join('; ')]
  }))
  return [HEADER, ...rows].map(row => row.map(cell).join(',')).join('\r\n') + '\r\n'
}

export function parseCsv(text: string): string[][] {
  const source = text.replace(/^\uFEFF/, '')
  const first = source.split(/\r?\n/, 1)[0]
  const separator = [',', ';', '\t'].sort((a, b) => first.split(b).length - first.split(a).length)[0]
  const rows: string[][] = []
  let row: string[] = [], value = '', quoted = false
  for (let i = 0; i < source.length; i++) {
    const char = source[i]
    if (quoted) {
      if (char === '"' && source[i + 1] === '"') { value += '"'; i++ }
      else if (char === '"') quoted = false
      else value += char
    } else if (char === '"' && value === '') quoted = true
    else if (char === separator) { row.push(value); value = '' }
    else if (char === '\n') { row.push(value.replace(/\r$/, '')); rows.push(row); row = []; value = '' }
    else value += char
  }
  if (quoted) throw new Error('A quoted cell in this file is never closed. Export it again as CSV.')
  if (value !== '' || row.length) { row.push(value.replace(/\r$/, '')); rows.push(row) }
  return rows.filter(cells => cells.some(item => item.trim() !== ''))
}

/** Merge a filled-in file. Blank cells change nothing; an unknown name rejects the file. */
export function mergeDocumentation(text: string, tables: SchemaTable[], context: DatasetContext) {
  const [header, ...rows] = parseCsv(text)
  const position = (name: string) => header?.findIndex(item => item.trim().toLowerCase().replace(/[\s-]+/g, '_') === name) ?? -1
  const [t, c, d, a] = HEADER.map(position)
  if (t < 0 || c < 0 || (d < 0 && a < 0)) throw new Error('The first row needs the headings table, column, description and also_called. Download the template to start from.')
  const notes = [...context.notes]
  const terms: ContextTerm[] = [...context.terms]
  const unknown: string[] = []
  let described = 0, named = 0
  for (const row of rows) {
    const read = (index: number) => (index < 0 ? '' : row[index] ?? '').trim().replace(/^'(?=[=+\-@])/, '')
    const [tableName, columnName] = [read(t), read(c)]
    const table = tables.find(item => item.name.toLowerCase() === tableName.toLowerCase())
    const column = columnName ? table?.columns.find(item => item.name.toLowerCase() === columnName.toLowerCase())?.name : null
    if (!table || column === undefined) { unknown.push(columnName ? `${tableName}.${columnName}` : tableName || '(blank table)'); continue }
    const description = read(d)
    const name = column ? `${table.name}.${column}` : table.name
    if (description.length > 500) throw new Error(`Nothing was saved. The description of ${name} is over 500 characters.`)
    const existing = notes.findIndex(note => note.table === table.name && note.column === column)
    const builtIn = context.database_notes.some(note => note.table === table.name && note.column === column && note.text === description)
    if (description && !(existing < 0 && builtIn) && notes[existing]?.text !== description) {
      const note = { table: table.name, column, text: description }
      if (existing < 0) notes.push(note); else notes[existing] = note
      described++
    }
    for (const phrase of read(a).split(/[;|]/).map(item => item.trim()).filter(Boolean)) {
      if (!/^[\p{L}\p{N}_][\p{L}\p{N}_ '&/-]{1,59}$/u.test(phrase)) throw new Error(`Nothing was saved. “${phrase.slice(0, 60)}” (${name}) must be 2 to 60 letters, numbers or spaces. Separate several names with semicolons.`)
      if (terms.some(term => term.phrase.toLowerCase() === phrase.toLowerCase() && term.table === table.name && term.column === column)) continue
      terms.push({ phrase, table: table.name, column, value: null }); named++
    }
  }
  if (unknown.length) throw new Error(`Nothing was saved. These are not in the connected database: ${unknown.slice(0, 5).join(', ')}${unknown.length > 5 ? ` and ${unknown.length - 5} more` : ''}.`)
  return { context: { ...context, notes, terms }, described, named }
}

export function withNote(context: DatasetContext, table: string, column: string | null, text: string): DatasetContext {
  const notes = context.notes.filter(note => note.table !== table || note.column !== column)
  return { ...context, notes: text.trim() ? [...notes, { table, column, text: text.trim() }] : notes }
}
