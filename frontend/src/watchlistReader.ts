import { fetchWatchlist, type WatchlistEntry } from './marketApi'

// One reader per signed-in ChatPage. The sidebar and watchlist share a
// request when opened together, including during React Strict Mode remounts.
export function createWatchlistReader() {
  let latest: Promise<WatchlistEntry[]> | undefined
  let expires = 0

  function load(): Promise<WatchlistEntry[]> {
    if (latest && Date.now() < expires) return latest
    expires = Infinity
    const request = fetchWatchlist()
      .then(items => {
        // A write finished while this GET was running. Join the new read
        // so an old response can't undo the write in the sidebar.
        if (latest !== request) return load()
        expires = Date.now() + 5000
        return items
      })
      .catch(error => {
        if (latest === request) latest = undefined
        throw error
      })
    latest = request
    return request
  }

  return { load, invalidate() { latest = undefined } }
}
