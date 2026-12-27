import { useEffect, useRef, useState } from "react";

function speechRecognitionConstructor() {
  if (typeof window === "undefined") return null;
  return window.SpeechRecognition || window.webkitSpeechRecognition || null;
}

export function useSpeechToText({
  draft,
  enabled = true,
  onTranscript,
}) {
  const [supported, setSupported] = useState(
    () => speechRecognitionConstructor() !== null,
  );
  const [listening, setListening] = useState(false);
  const [error, setError] = useState("");
  const recognitionRef = useRef(null);
  const listeningRef = useRef(false);
  const disposedRef = useRef(false);
  const draftRef = useRef(draft);
  const baseDraftRef = useRef("");
  const onTranscriptRef = useRef(onTranscript);

  draftRef.current = draft;
  onTranscriptRef.current = onTranscript;

  useEffect(() => {
    const Constructor = speechRecognitionConstructor();
    setSupported(Constructor !== null);
    if (!Constructor) return undefined;

    disposedRef.current = false;
    const recognition = new Constructor();
    recognition.continuous = false;
    recognition.interimResults = true;
    recognition.lang = "en-IN";
    recognitionRef.current = recognition;

    recognition.onstart = () => {
      if (!disposedRef.current) setListening(true);
    };
    recognition.onresult = (event) => {
      let finalTranscript = "";
      let interimTranscript = "";
      for (let index = 0; index < event.results.length; index += 1) {
        const result = event.results[index];
        const text = result[0]?.transcript || "";
        if (result.isFinal) finalTranscript += text;
        else interimTranscript += text;
      }

      const recognized = `${finalTranscript}${interimTranscript}`.trim();
      const base = baseDraftRef.current.trim();
      const combined = [base, recognized].filter(Boolean).join(" ");
      onTranscriptRef.current(combined);
    };
    recognition.onerror = (event) => {
      if (disposedRef.current) return;
      const messages = {
        "not-allowed": "Microphone access was denied. Check your browser permission.",
        "audio-capture": "No microphone was found. Check your audio input.",
        "no-speech": "No speech was detected. Please try again.",
        network: "Voice input is unavailable because of a network error.",
      };
      const message = messages[event.error] || "Voice input failed. Please try again.";
      setError(message);
      listeningRef.current = false;
      setListening(false);
    };
    recognition.onend = () => {
      if (disposedRef.current) return;
      listeningRef.current = false;
      setListening(false);
    };

    return () => {
      disposedRef.current = true;
      recognition.onstart = null;
      recognition.onresult = null;
      recognition.onerror = null;
      recognition.onend = null;
      try {
        recognition.abort();
      } catch {
        // Some browsers throw when aborting an inactive recognition instance.
      }
      recognitionRef.current = null;
    };
  }, []);

  function toggleListening() {
    const recognition = recognitionRef.current;
    if (!supported || !enabled || !recognition) return;
    if (listeningRef.current) {
      listeningRef.current = false;
      setListening(false);
      recognition.stop();
      return;
    }

    setError("");
    baseDraftRef.current = draftRef.current;
    try {
      recognition.start();
      listeningRef.current = true;
      setListening(true);
    } catch {
      setError("Voice input could not start. Please try again.");
    }
  }

  return {
    error,
    listening,
    supported,
    toggleListening,
  };
}
