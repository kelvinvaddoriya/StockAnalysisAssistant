import { useEffect, useState } from 'react'
import { fetchDiscoverFeed, type DiscoverStory } from '../marketApi'

export default function DiscoverView({
  onOpenStock,
  onAskFollowUp,
}: {
  onOpenStock: (symbol: string) => void
  onAskFollowUp: (story: DiscoverStory, prompt: string) => void
}) {
  const [stories, setStories] = useState<DiscoverStory[]>([])
  const [selected, setSelected] = useState<DiscoverStory | null>(null)
  const [followUp, setFollowUp] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [reloadKey, setReloadKey] = useState(0)

  useEffect(() => {
    let cancelled = false
    Promise.resolve()
      .then(() => {
        if (!cancelled) {
          setLoading(true)
          setError('')
        }
        return fetchDiscoverFeed(18)
      })
      .then(items => {
        if (!cancelled) setStories(items)
      })
      .catch(err => {
        if (!cancelled) setError(err instanceof Error ? err.message : 'Could not load Discover feed')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => { cancelled = true }
  }, [reloadKey])

  function submitFollowUp(e: React.FormEvent) {
    e.preventDefault()
    if (!selected || !followUp.trim()) return
    onAskFollowUp(selected, followUp.trim())
    setFollowUp('')
  }

  if (selected) {
    return (
      <div className="view-scroll">
        <div className="view-inner">
          <div>
            <button type="button" className="rbtn" onClick={() => setSelected(null)}>
              ← Back to Discover
            </button>
          </div>

          <article className="panel-card story-reader">
            <div className="story-meta">
              <span>{selected.provider}</span>
              {selected.pubDate && <span>· {selected.pubDate.slice(0, 10)}</span>}
            </div>
            <h2 className="story-headline">{selected.title}</h2>
            <div className="quick-pills">
              {selected.tickers.map(t => (
                <button key={t} type="button" className="preset-pill" onClick={() => onOpenStock(t)}>
                  {t}
                </button>
              ))}
              {selected.url && (
                <a
                  href={selected.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="rbtn"
                >
                  Read source ↗
                </a>
              )}
            </div>
            {selected.summary && <p className="story-summary">{selected.summary}</p>}
          </article>

          <div className="panel-card">
            <div className="calc-section-label">Related Questions</div>
            <div className="related-list">
              {selected.relatedQuestions.map((q, idx) => (
                <button
                  key={idx}
                  type="button"
                  className="related-btn"
                  onClick={() => onAskFollowUp(selected, q)}
                >
                  <span>{q}</span>
                  <span>→</span>
                </button>
              ))}
            </div>
          </div>

          <form onSubmit={submitFollowUp} className="discover-followup">
            <input
              type="text"
              className="ticker-search-input"
              aria-label="Ask a follow-up" placeholder={`Ask Bourse a follow-up about ${selected.tickers[0] ?? 'this story'}…`}
              value={followUp}
              onChange={e => setFollowUp(e.target.value)}
              maxLength={400}
            />
            <button type="submit" disabled={!followUp.trim()} className="rbtn rbtn-accent">Ask Bourse</button>
          </form>
        </div>
      </div>
    )
  }

  const [hero, ...rest] = stories

  return (
    <div className="view-scroll">
      <div className="view-inner">
        <div className="view-head">
          <div>
            <h2 className="view-title">Discover</h2>
            <p className="view-sub">Explore market news and ask follow-up questions about each story.</p>
          </div>
          <button
            type="button"
            className="rbtn"
            onClick={() => setReloadKey(k => k + 1)}
            disabled={loading}
          >
            Refresh
          </button>
        </div>

        {error && <div className="inline-err" role="alert">{error}</div>}

        {loading ? (
          <div className="view-loading">Loading market briefings…</div>
        ) : !hero ? (
          <div className="view-empty">No market stories available right now.</div>
        ) : (
          <>
            <div className="discover-hero" onClick={() => setSelected(hero)} role="button" tabIndex={0}
              onKeyDown={e => {
                if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) {
                  e.preventDefault()
                  setSelected(hero)
                }
              }}>
              <div className="story-meta">
                <span>Featured</span>
                <span>· {hero.provider}</span>
                {hero.pubDate && <span>· {hero.pubDate.slice(0, 10)}</span>}
              </div>
              <h3 className="discover-hero-title">{hero.title}</h3>
              {hero.summary && <p className="discover-card-summary">{hero.summary}</p>}
              <div className="quick-pills">
                {hero.tickers.map(t => (
                  <button
                    key={t}
                    type="button"
                    className="preset-pill"
                    onClick={e => { e.stopPropagation(); onOpenStock(t) }}
                  >
                    {t}
                  </button>
                ))}
              </div>
            </div>

            <div className="discover-grid">
              {rest.map(story => (
                <div
                  key={story.id}
                  className="discover-card"
                  onClick={() => setSelected(story)}
                  role="button"
                  tabIndex={0}
                  onKeyDown={e => {
                if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) {
                  e.preventDefault()
                  setSelected(story)
                }
              }}
                >
                  <div className="story-meta">
                    <span>{story.provider}</span>
                    {story.pubDate && <span>· {story.pubDate.slice(0, 10)}</span>}
                  </div>
                  <h4 className="discover-card-title">{story.title}</h4>
                  {story.summary && <p className="discover-card-summary">{story.summary}</p>}
                  <div className="quick-pills">
                    {story.tickers.map(t => (
                      <button
                        key={t}
                        type="button"
                        className="mini-btn"
                        onClick={e => { e.stopPropagation(); onOpenStock(t) }}
                      >
                        {t}
                      </button>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </>
        )}
      </div>
    </div>
  )
}
