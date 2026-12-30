import { useEffect, useRef, useState } from 'react'
import { supabase } from './supabase'

interface Props {
  user: { email: string; id: string }
  displayName: string
  avatarUrl: string
  onSave: (displayName: string, avatarUrl: string) => void
}

const AVATAR_PX = 256              // rendered at 32–64px; 256 covers 4x displays
const MAX_UPLOAD_BYTES = 10 * 1024 * 1024
const ACCEPTED = ['image/jpeg', 'image/png', 'image/webp']

/** Downscale and re-encode an uploaded photo to a small square JPEG data URL.
 *  The avatar lives in localStorage (about a 5 MB quota per origin). A raw phone
 *  photo is 3–8 MB as a data URL, so storing it as-is made setItem throw. */
function compressAvatar(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file)
    const img = new Image()
    img.onload = () => {
      URL.revokeObjectURL(url)
      // centre-crop to a square, then scale down
      const side = Math.min(img.naturalWidth, img.naturalHeight)
      const sx = (img.naturalWidth - side) / 2
      const sy = (img.naturalHeight - side) / 2
      const out = Math.min(AVATAR_PX, side)
      const canvas = document.createElement('canvas')
      canvas.width = canvas.height = out
      const ctx = canvas.getContext('2d')
      if (!ctx) return reject(new Error('Canvas unavailable'))
      ctx.drawImage(img, sx, sy, side, side, 0, 0, out, out)
      resolve(canvas.toDataURL('image/jpeg', 0.85))
    }
    img.onerror = () => { URL.revokeObjectURL(url); reject(new Error('Unreadable image')) }
    img.src = url
  })
}

function getInitials(name: string, email: string) {
  if (name.trim()) {
    return name.trim().split(/\s+/).map(p => p[0]?.toUpperCase() ?? '').slice(0, 2).join('')
  }
  return email[0]?.toUpperCase() ?? '?'
}

export default function SettingsPage({ user, displayName: initialName, avatarUrl: initialAvatar, onSave }: Props) {
  const [name, setName] = useState(initialName)
  const [avatar, setAvatar] = useState(initialAvatar)
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const [error, setError] = useState('')
  const fileRef = useRef<HTMLInputElement>(null)
  const saveTimerRef = useRef<number | null>(null)

  useEffect(() => () => {
    if (saveTimerRef.current !== null) window.clearTimeout(saveTimerRef.current)
  }, [])

  async function handleFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    setError('')
    if (!ACCEPTED.includes(file.type)) {
      setError('Please choose a JPG, PNG or WebP image.')
      return
    }
    if (file.size > MAX_UPLOAD_BYTES) {
      setError('That image is over 10 MB. Please choose a smaller one.')
      return
    }
    try {
      setAvatar(await compressAvatar(file))
    } catch {
      setError("Couldn't read that image. Try a different file.")
    }
  }

  function removeAvatar() {
    setAvatar('')
  }

  async function handleSave() {
    setSaving(true)
    setError('')
    const { error: updateError } = await supabase.auth.updateUser({ data: { display_name: name.trim() } })
      .catch(() => ({ error: { message: 'Check your connection and try again.' } }))
    if (updateError) {
      setError(`Couldn't save your name: ${updateError.message}`)
      setSaving(false)
      return
    }
    try {
      if (avatar) {
        localStorage.setItem(`bourse-avatar-${user.id}`, avatar)
      } else {
        localStorage.removeItem(`bourse-avatar-${user.id}`)
      }
    } catch {
      setError("Your name was saved, but the photo couldn't be stored in this browser.")
    }
    onSave(name.trim(), avatar)
    setSaving(false)
    setSaved(true)
    if (saveTimerRef.current !== null) window.clearTimeout(saveTimerRef.current)
    saveTimerRef.current = window.setTimeout(() => setSaved(false), 2200)
  }

  const initials = getInitials(name, user.email)

  return (
    <div className="settings-page">
      <div className="settings-body">

        {/* ── Profile ── */}
        <section className="settings-section">
          <div className="settings-section-label">Profile</div>

          <div className="settings-avatar-row">
            <div className="settings-avatar-wrap">
              <button className="settings-avatar-btn" onClick={() => fileRef.current?.click()} title="Upload photo" aria-label="Upload profile photo">
                {avatar
                  ? <img src={avatar} alt="Your profile photo" className="settings-avatar-img" />
                  : <span className="settings-avatar-initials">{initials}</span>
                }
                <div className="settings-avatar-overlay">
                  <svg viewBox="0 0 20 20" width="15" height="15" fill="none" aria-hidden="true">
                    <path d="M13 3H7L5 6H3a1 1 0 0 0-1 1v9a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1V7a1 1 0 0 0-1-1h-2L13 3z" stroke="currentColor" strokeWidth="1.3" strokeLinejoin="round"/>
                    <circle cx="10" cy="11" r="2.5" stroke="currentColor" strokeWidth="1.3"/>
                  </svg>
                </div>
              </button>
              <input ref={fileRef} type="file" accept="image/jpeg,image/png,image/webp" onChange={handleFileChange} style={{ display: 'none' }} />
            </div>
            <div className="settings-avatar-meta">
              <div className="settings-avatar-name">{name || user.email}</div>
              <div className="settings-avatar-sub">Click to upload · JPG, PNG, WebP</div>
              {avatar && (
                <button className="settings-avatar-remove" onClick={removeAvatar}>Remove photo</button>
              )}
            </div>
          </div>

          <div className="settings-field">
            <label className="settings-label" htmlFor="settings-name">Display name</label>
            <input
              id="settings-name"
              className="settings-input"
              value={name}
              onChange={e => setName(e.target.value)}
              placeholder="Your name"
              maxLength={64}
              onKeyDown={e => e.key === 'Enter' && handleSave()}
            />
          </div>

          <div className="settings-field">
            <label className="settings-label" htmlFor="settings-email">Email</label>
            <input id="settings-email" className="settings-input settings-input-readonly" value={user.email} readOnly />
          </div>

          {error && <p className="settings-error" role="alert">{error}</p>}

          <button
            className={`settings-save${saved ? ' saved' : ''}`}
            onClick={handleSave}
            disabled={saving || saved}
          >
            {saved ? '✓  Saved' : saving ? 'Saving…' : 'Save changes'}
          </button>
        </section>

        {/* ── How to use ── */}
        <section className="settings-section">
          <div className="settings-section-label">How to use Bourse</div>

          <div className="guide-grid">
            <div className="guide-step">
              <div className="guide-num">01</div>
              <div className="guide-content">
                <div className="guide-heading">Ask the AI analyst desk</div>
                <div className="guide-body">
                  Type a company name, ticker, or plain-English question — e.g. "What is Apple's current P/E and free cash flow?" or
                  "Summarise NVDA's analyst targets and recent news." Bourse pulls live data and explains it clearly.
                </div>
              </div>
            </div>

            <div className="guide-step">
              <div className="guide-num">02</div>
              <div className="guide-content">
                <div className="guide-heading">Explore Markets, Stock Profiles &amp; Watchlist</div>
                <div className="guide-body">
                  Use the sidebar tabs to scan daily Market Movers &amp; Screeners, inspect tabbed Stock Profiles
                  (Overview, Financials, Statistics, Forecast), compare up to 4 stocks side-by-side, track your Watchlist,
                  and run DCF or CAGR valuations.
                </div>
              </div>
            </div>

            <div className="guide-step">
              <div className="guide-num">03</div>
              <div className="guide-content">
                <div className="guide-heading">Start a new enquiry</div>
                <div className="guide-body">
                  Press the "New enquiry" button at the top of the sidebar to open a fresh
                  session. Each enquiry is stored independently so you can return to any of them later.
                </div>
              </div>
            </div>

            <div className="guide-step">
              <div className="guide-num">04</div>
              <div className="guide-content">
                <div className="guide-heading">Switch themes</div>
                <div className="guide-body">
                  Use the sun / moon icon in the top-right corner to toggle between dark and light
                  mode. Your preference is saved in the browser and restored on every visit.
                </div>
              </div>
            </div>
          </div>
        </section>

      </div>
    </div>
  )
}
