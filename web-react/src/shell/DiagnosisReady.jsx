import { useEffect } from 'react'
import { diagnosisReady } from './diagnosis'

export default function DiagnosisReady({ children }) {
  useEffect(() => { diagnosisReady() }, [])
  return children
}
