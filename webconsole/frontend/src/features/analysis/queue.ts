// One request after another: a page with several charts must not take all database connections.
let last: Promise<unknown> = Promise.resolve()
export function oneAtATime<T>(job: () => Promise<T>): Promise<T> {
  const next = last.then(job, job)
  last = next.catch(() => undefined)
  return next
}
