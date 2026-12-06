/* Opening a page full screen, and leaving it. A file of its own so PageFrame can import it
   without importing the screen that imports PageFrame. */

import { go } from '../../shell/nav'

/* Where full screen was opened from. Set by openFull, read once by the back button. A page
   reached by a reload or a pasted address has nothing behind it in this app, so back there is a
   step to the chat rather than a history.back() that would close the app. */
let cameFromChat = false

export function openFull(id, slug) {
  cameFromChat = true
  // The chat entry is rewritten to name the page first, so the back lands on that page's tab
  // instead of on the conversation. The chat reads the slug once and takes it off again.
  go('chat', '#/a/' + id + '/' + slug, true)
  go('page', '#/a/' + id + '/' + slug)
}

export function leave(id, slug) {
  if (cameFromChat) {
    cameFromChat = false
    window.history.back()
    return
  }
  go('chat', '#/a/' + id + '/' + slug, true)
}
