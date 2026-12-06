import { useSyncExternalStore } from 'react'
import { subscribe, snapshot, lastInboxChange } from './fleetStore'

/* What the front desk has not told yet, for the orb, and the last thing that changed, for the call.
 *
 * The shell only draws the unread count. The call uses the last change to close a row that a
 * newer item replaced. Keep the same snapshot while other parts of the fleet change.
 */
let current = { untold: 0, change: null }

function read() {
  const untold = snapshot().inbox?.untold || 0
  const change = lastInboxChange()
  if (current.untold !== untold || current.change !== change) current = { untold, change }
  return current
}

export default function useInbox() {
  return useSyncExternalStore(subscribe, read)
}
