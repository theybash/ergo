import { useEffect, useRef, useState } from 'react'
import cc from '../../data/api'
import { askApp, inApp, tellApp } from '../../shell/native'
import './focus.css'

const STARTERS = {
  'com.instagram.android': 'Instagram',
  'com.google.android.youtube': 'YouTube',
  'com.twitter.android': 'X',
  'com.reddit.frontpage': 'Reddit',
  'com.facebook.katana': 'Facebook',
  'com.snapchat.android': 'Snapchat',
}

export default function FocusRow() {
  const [state, setState] = useState(null)
  const [rules, setRules] = useState(null)
  const [installed, setInstalled] = useState(null)
  const readingApps = useRef(false)
  const rulesRead = useRef(0)
  const statusRead = useRef(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const native = inApp()

  useEffect(function () {
    let alive = true
    async function read() {
      if (document.visibilityState !== 'visible') { return }
      const request = ++rulesRead.current
      if (native) {
        const statusRequest = ++statusRead.current
        askApp('focusStatus').then(function (result) {
          if (alive && statusRequest === statusRead.current && result) { setState(result) }
        })
      }
      try {
        const result = await cc.focus()
        if (!alive || request !== rulesRead.current) { return }
        setRules(result)
      } catch (err) {
        if (alive && request === rulesRead.current) { setError(err.message) }
      }
    }
    read()
    window.addEventListener('focus', read)
    document.addEventListener('visibilitychange', read)
    return function () {
      alive = false
      window.removeEventListener('focus', read)
      document.removeEventListener('visibilitychange', read)
    }
  }, [native])

  async function flip(on) {
    setBusy(true)
    setError('')
    const request = ++statusRead.current
    const result = await askApp(on ? 'focusStart' : 'focusStop')
    if (request === statusRead.current && result) { setState(result) }
    if (!result) { setError('The Android app did not answer.') }
    setBusy(false)
  }

  async function save(settings) {
    setBusy(true)
    setError('')
    try {
      const result = await cc.saveFocus(settings)
      rulesRead.current += 1
      setRules(result)
      if (native) {
        tellApp('focusRules', { apps: result.apps, look: result.look })
      }
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  async function readApps(event) {
    if (!event.currentTarget.open || !native || installed || readingApps.current) { return }
    readingApps.current = true
    try {
      const result = await askApp('focusApps')
      if (Array.isArray(result?.apps)) { setInstalled(result.apps) }
    } finally {
      readingApps.current = false
    }
  }

  function toggleApp(pkg, enabled) {
    const apps = new Set(rules.apps)
    if (enabled) { apps.add(pkg) } else { apps.delete(pkg) }
    return save({ apps: [...apps] })
  }

  const line = !native ? 'Turn the nudge on or off in the Android app.'
    : !state ? 'Update the app to use the focus nudge.'
      : !state.on ? 'Off.'
        : !state.usage ? 'Needs usage access.'
          : !state.overlay ? 'Needs Display over other apps.' : 'On. The app in front stays on the phone.'
  const labels = new Map(Object.entries(STARTERS))
  for (const item of installed || []) { labels.set(item.package, item.label) }
  for (const pkg of rules?.apps || []) {
    if (!labels.has(pkg)) { labels.set(pkg, pkg) }
  }
  const choices = [...labels].sort(function (a, b) { return a[1].localeCompare(b[1]) })
  return (
    <div className="cf-meter" id="cf-focus">
      <div className="cf-meter-line cf-vm-line">
        <span className="cf-meter-label" id="cf-focus-h">Focus nudge</span>
        <label className="cf-check">
          <input type="checkbox" aria-labelledby="cf-focus-h" checked={!!state?.on}
            disabled={!native || busy || !state} onChange={function (event) { flip(event.target.checked) }} />
          On
        </label>
      </div>
      <p className="cf-note">{line}</p>
      {native && state?.on && (!state.usage || !state.overlay) ? (
        <button className="chip" type="button" onClick={function () { flip(true) }}>Give access</button>
      ) : null}
      {rules ? (
        <details className="cf-focus-settings" onToggle={readApps}>
          <summary>Settings</summary>
          <fieldset>
            <legend>Look</legend>
            <div className="cf-focus-looks">
              {[['A', 'Bottom card'], ['B', 'Full screen']].map(function ([look, label]) {
                return (
                  <label key={look}>
                    <input type="radio" name="focus-look" value={look}
                      checked={rules.look === look} disabled={busy}
                      onChange={function () { save({ look }) }} />
                    {label}
                  </label>
                )
              })}
            </div>
          </fieldset>
          <p className="note">While an agent works on your message, Instagram nudges as soon as it opens. Other watched apps nudge after five minutes in a row.</p>
          <fieldset>
            <legend>Watched apps</legend>
            <div className="cf-focus-apps">
              {choices.map(function ([pkg, label]) {
                const checked = rules.apps.includes(pkg)
                return (
                  <label key={pkg}>
                    <input type="checkbox" checked={checked} disabled={busy || (!checked && rules.apps.length >= 30)}
                      onChange={function (event) { toggleApp(pkg, event.target.checked) }} />
                    {label}
                  </label>
                )
              })}
            </div>
          </fieldset>
        </details>
      ) : null}
      {error ? <p className="cf-note" role="status">{error}</p> : null}
    </div>
  )
}
