const SETUP = 'Schema Explorer, under Dashboard data'

/** An error from a dashboard, with a way to fix it when data still has to be chosen. */
export function MetricProblem({ message, className = 'mt-4 text-sm text-amber-200' }: { message: string; className?: string }) {
  return <p role="alert" className={className}>{message}{message.includes(SETUP) && <a href="#schema-explorer" className="ml-2 whitespace-nowrap text-accent underline">Choose tables</a>}</p>
}
