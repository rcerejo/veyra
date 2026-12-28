export function EventOptions({ id, names }: { id: string; names: string[] }) {
  return <datalist id={id}>{names.map(name => <option key={name} value={name}/>)}</datalist>
}
