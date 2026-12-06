/* The one open Q&A page. It reads the live Q&A from the posts store, so an agent's update shows
   in place, and no card folding in the chat can close it. */
import { useEffect, useState } from 'react'
import usePosts from '../../data/postsStore'
import { closeQa } from '../../data/qaOpen'
import { QAPage } from './QACard'

export default function QAHost({ open }) {
  const posts = usePosts()
  const [toast, setToast] = useState('')
  useEffect(function () {
    if (!toast) { return undefined }
    const t = window.setTimeout(function () { setToast('') }, 1600)
    return function () { window.clearTimeout(t) }
  }, [toast])
  const post = posts.list.find(function (p) { return p.qa && p.qa.id === open.id })
  const qa = post ? post.qa : open.qa
  return (
    <>
      <QAPage key={open.id} qa={{ ...qa, agentName: open.name }} onToast={setToast} onClose={closeQa} />
      <div className={'fd-toast' + (toast ? ' on' : '')} role="status">{toast}</div>
    </>
  )
}
