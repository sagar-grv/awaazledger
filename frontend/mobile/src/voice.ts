import { Capacitor, registerPlugin } from '@capacitor/core'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { Language } from './api'

const speech = registerPlugin<{
  capabilities: () => Promise<{ microphone: boolean }>
  listen: (options: { language: Language }) => Promise<{ transcript: string }>
  cancel: () => Promise<void>
  speak: (options: { text: string }) => Promise<void>
  stop: () => Promise<void>
}>('SandboxSpeech')

export function useAndroidSpeech() {
  const native = Capacitor.getPlatform() === 'android' && Capacitor.isPluginAvailable('SandboxSpeech')
  const [microphone, setMicrophone] = useState(false)
  const [listening, setListening] = useState(false)
  const recognition = useRef<symbol | null>(null)

  useEffect(() => {
    if (!native) return
    let active = true
    void speech.capabilities().then(result => {
      if (active) setMicrophone(result.microphone)
    }).catch(() => {})
    return () => {
      active = false
      recognition.current = null
      void speech.cancel().catch(() => {})
      void speech.stop().catch(() => {})
    }
  }, [native])

  async function listen(language: Language, apply: (transcript: string) => void, onError: (error: string) => void) {
    if (!microphone || recognition.current) return
    const request = Symbol('microphone request')
    recognition.current = request
    setListening(true)
    try {
      const { transcript } = await speech.listen({ language })
      if (recognition.current === request) apply(transcript)
    } catch (error) {
      if (recognition.current === request) onError((error as Error).message)
    } finally {
      if (recognition.current === request) {
        recognition.current = null
        setListening(false)
      }
    }
  }

  const cancel = useCallback(() => {
    if (!recognition.current) return
    recognition.current = null
    setListening(false)
    void speech.cancel().catch(() => {})
  }, [])

  const stop = useCallback(() => {
    if (native) void speech.stop().catch(() => {})
  }, [native])

  return {
    native, microphone, listening, listen, cancel,
    speak: (text: string) => speech.speak({ text }),
    stop,
  }
}
