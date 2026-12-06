/* A screen that lives in its own file, fetched the first time it opens.

   A page can stay open on the phone for days. When a new build lands, the old hashed files are
   gone from dist, so a page from the old build asks for a file the daemon no longer has. React
   would then drop the whole app and leave a blank page. Instead the page reloads once, which
   fetches the new build. The stamp in sessionStorage limits each build to one reload a minute.
   If it still fails, keep the rest of the console usable. */

import { createElement, lazy } from 'react'

const KEY = 'cc-lazy-reload'

const unavailable = {
  default: function ScreenUnavailable() {
    return createElement('p', { role: 'alert' }, 'This screen could not load. ',
      createElement('button', {
        type: 'button', className: 'btn sm', onClick: function () { window.location.reload() },
      }, 'Reload'))
  },
}

export default function lazyFile(load) {
  return lazy(function () {
    return load().catch(function () {
      // Keep calls up and leave the other screens available when the device is offline.
      if (window.ccCallLive || navigator.onLine === false) { return unavailable }
      // The entry filename changes with the build. This helper can keep its own filename.
      const entry = document.querySelector('script[type="module"][src]')?.src || import.meta.url
      const key = KEY + ':' + entry
      let last = 0
      try { last = Number(sessionStorage.getItem(key)) || 0 } catch { return unavailable }
      if (Date.now() - last < 60000) { return unavailable }
      try { sessionStorage.setItem(key, String(Date.now())) } catch { return unavailable }
      window.location.reload()
      // The page is going away. A promise that never settles keeps React waiting until it does.
      return new Promise(function () {})
    })
  })
}
