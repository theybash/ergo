import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './styles/app.css'
import App from './App.jsx'
import DiagnosisReady from './shell/DiagnosisReady.jsx'
import { installDiagnosis } from './shell/diagnosis'
import { installAwayReload } from './shell/awayReload'
import './styles/embed.css'

/* Inside Ergo Launcher's chat drawer (?embed=1): only the screen, no top bar and no tab bar. The
   launcher adds "glass" while the drawer is part way open, so home shows through, and takes it
   off when he drags it all the way up. */
if (new URLSearchParams(window.location.search).has('embed')) {
  document.documentElement.classList.add('embed')
}
window.ccGlass = function (on) { document.documentElement.classList.toggle('glass', !!on) }

// Phone diagnosis: fixed page events and numbers only. See shell/diagnosis.js.
installDiagnosis()

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <DiagnosisReady><App /></DiagnosisReady>
  </StrictMode>,
)

// Back after a long time away, the page starts over, but never under a call. See shell/awayReload.js.
installAwayReload()

// The service worker does nothing. It exists so the page can be installed.
try {
  if ('serviceWorker' in navigator) {
    window.addEventListener('load', function () {
      navigator.serviceWorker.register('/sw.js').catch(function () {})
    })
  }
} catch {
  // An old browser blocks the check itself. The page still runs.
}
