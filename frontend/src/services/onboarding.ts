const DATABASE = /\.(db|sqlite|sqlite3)$/i
const SHEET = /\.(csv|tsv|txt|xlsx|xlsm)$/i

export function uploadProblem(files: Pick<File, 'name' | 'size'>[]): string | null {
  const unknown = files.find(file => !DATABASE.test(file.name) && !SHEET.test(file.name))
  if (unknown) return `${unknown.name} cannot be read. Choose CSV or Excel (.xlsx) files, or one SQLite database (.db, .sqlite or .sqlite3).`
  if (files.length > 1 && files.some(file => DATABASE.test(file.name))) return 'Upload a SQLite database on its own. Several CSV or Excel files can be uploaded together.'
  if (files.length > 20) return 'Upload at most 20 files at once.'
  const empty = files.find(file => !file.size)
  if (empty) return `${empty.name} is empty. Export it again with data in it.`
  if (files.reduce((sum, file) => sum + file.size, 0) > 100 * 1024 * 1024) return 'This is over the 100 MB upload limit. Export a shorter period.'
  return null
}

const HISTORY = 'veyra-recent'

/** The last questions asked in this browser, newest first. Kept per database. */
export function recentQuestions(database: string): string[] {
  try {
    const stored: unknown = JSON.parse(localStorage.getItem(HISTORY) ?? '{}')
    const list = (stored as Record<string, unknown>)?.[database]
    return Array.isArray(list) ? list.filter((item): item is string => typeof item === 'string') : []
  } catch { return [] }
}

export function rememberQuestion(database: string, question: string): string[] {
  const list = [question, ...recentQuestions(database).filter(item => item.toLowerCase() !== question.toLowerCase())].slice(0, 8)
  try { localStorage.setItem(HISTORY, JSON.stringify({ ...JSON.parse(localStorage.getItem(HISTORY) ?? '{}'), [database]: list })) } catch { /* Storage may be full or blocked; history is only a convenience. */ }
  return list
}
