export default function MicMark({ on }) {
  if (!on) { return null }
  return <svg className="ch-mic-mark" viewBox="0 0 24 24" width="12" height="12"
    role="img" aria-label="Dictated" fill="none" stroke="currentColor" strokeWidth="1.7"
    strokeLinecap="round" strokeLinejoin="round">
    <rect x="9" y="2" width="6" height="12" rx="3" />
    <path d="M5 10v2a7 7 0 0 0 14 0v-2M12 19v3M8 22h8" />
  </svg>
}
