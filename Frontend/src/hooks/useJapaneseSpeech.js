import { useCallback, useEffect, useRef, useState } from 'react'

function speechIsSupported() {
  return Boolean(
    typeof window !== 'undefined'
      && 'speechSynthesis' in window
      && window.speechSynthesis
      && 'SpeechSynthesisUtterance' in window
      && typeof window.SpeechSynthesisUtterance === 'function',
  )
}

function selectJapaneseVoice(voices) {
  const normalized = voices.map((voice) => ({
    voice,
    language: String(voice.lang || '').toLowerCase(),
  }))
  return (
    normalized.find(({ language }) =>
      language === 'ja-jp' || language.startsWith('ja-jp-'),
    )?.voice
    || normalized.find(({ language }) => language.startsWith('ja'))?.voice
    || null
  )
}

export default function useJapaneseSpeech({ onError } = {}) {
  const [speakingId, setSpeakingId] = useState(null)
  const isSupported = speechIsSupported()
  const mountedRef = useRef(true)
  const activeIdRef = useRef(null)
  const utteranceRef = useRef(null)
  const voicesRef = useRef([])
  const onErrorRef = useRef(onError)

  useEffect(() => {
    onErrorRef.current = onError
  }, [onError])

  const refreshVoices = useCallback(() => {
    if (!isSupported) return
    voicesRef.current = window.speechSynthesis.getVoices?.() || []
  }, [isSupported])

  const clearUtterance = useCallback((utterance) => {
    if (utteranceRef.current !== utterance) return
    utteranceRef.current = null
    activeIdRef.current = null
    if (mountedRef.current) setSpeakingId(null)
  }, [])

  useEffect(() => {
    mountedRef.current = true
    if (!isSupported) {
      return () => {
        mountedRef.current = false
      }
    }

    const synthesis = window.speechSynthesis
    refreshVoices()
    synthesis.addEventListener?.('voiceschanged', refreshVoices)

    return () => {
      mountedRef.current = false
      synthesis.removeEventListener?.('voiceschanged', refreshVoices)
      if (utteranceRef.current) {
        utteranceRef.current.onstart = null
        utteranceRef.current.onend = null
        utteranceRef.current.onerror = null
      }
      utteranceRef.current = null
      activeIdRef.current = null
      synthesis.cancel()
    }
  }, [isSupported, refreshVoices])

  const stop = useCallback(() => {
    if (!isSupported) return
    const currentUtterance = utteranceRef.current
    if (currentUtterance) {
      currentUtterance.onstart = null
      currentUtterance.onend = null
      currentUtterance.onerror = null
    }
    window.speechSynthesis.cancel()
    utteranceRef.current = null
    activeIdRef.current = null
    if (mountedRef.current) setSpeakingId(null)
  }, [isSupported])

  const speak = useCallback(({ id, text }) => {
    const normalizedText = String(text ?? '').trim()
    if (!isSupported || !normalizedText) return false

    if (activeIdRef.current === id) {
      stop()
      return true
    }

    const synthesis = window.speechSynthesis
    if (utteranceRef.current) {
      utteranceRef.current.onstart = null
      utteranceRef.current.onend = null
      utteranceRef.current.onerror = null
    }
    synthesis.cancel()

    const utterance = new window.SpeechSynthesisUtterance(normalizedText)
    const voices = voicesRef.current.length
      ? voicesRef.current
      : synthesis.getVoices?.() || []
    const japaneseVoice = selectJapaneseVoice(voices)

    utterance.lang = 'ja-JP'
    utterance.rate = 0.9
    if (japaneseVoice) utterance.voice = japaneseVoice

    utterance.onstart = () => {
      if (
        mountedRef.current
        && utteranceRef.current === utterance
        && activeIdRef.current === id
      ) {
        setSpeakingId(id)
      }
    }
    utterance.onend = () => clearUtterance(utterance)
    utterance.onerror = () => {
      clearUtterance(utterance)
      onErrorRef.current?.()
    }

    utteranceRef.current = utterance
    activeIdRef.current = id

    try {
      // Mobile browsers can leave the synthesis engine paused after the page
      // regains focus. Resume while still inside the user's tap/click gesture.
      synthesis.resume?.()
      synthesis.speak(utterance)
      return true
    } catch {
      clearUtterance(utterance)
      onErrorRef.current?.()
      return false
    }
  }, [clearUtterance, isSupported, stop])

  return {
    isSupported,
    isSpeaking: speakingId !== null,
    speakingId,
    speak,
    stop,
  }
}
