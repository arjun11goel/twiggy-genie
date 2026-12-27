import { useCallback, useRef, useState } from "react";

interface Recognition {
  lang: string;
  interimResults: boolean;
  onresult: (event: { results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal: boolean }> }) => void;
  onend: () => void;
  onerror: (event: { error: string }) => void;
  start(): void;
  stop(): void;
}

const RecognitionClass = (
  window as unknown as Record<string, (new () => Recognition) | undefined>
)[("SpeechRecognition" in window ? "SpeechRecognition" : "webkitSpeechRecognition") as string];

export const canListen = Boolean(RecognitionClass);
export const canSpeak = "speechSynthesis" in window;

/** Speech to text with the browser's own engine. en-IN also handles Hinglish. */
export function useListening(onText: (text: string, final: boolean) => void, onProblem: (message: string) => void) {
  const [listening, setListening] = useState(false);
  const current = useRef<Recognition | null>(null);

  const toggle = useCallback(() => {
    if (current.current) {
      current.current.stop();
      return;
    }
    if (!RecognitionClass) return;
    const recognition = new RecognitionClass();
    recognition.lang = "en-IN";
    recognition.interimResults = true;
    recognition.onresult = ({ results }) => {
      const parts = Array.from(results);
      onText(parts.map((r) => r[0].transcript).join(""), parts.every((r) => r.isFinal));
    };
    recognition.onerror = ({ error }) => {
      if (error === "not-allowed") onProblem("Allow microphone access in the browser to speak your order.");
      else if (error !== "aborted") onProblem("I did not catch that. Try again or type your order.");
    };
    recognition.onend = () => {
      current.current = null;
      setListening(false);
    };
    current.current = recognition;
    setListening(true);
    recognition.start();
  }, [onText, onProblem]);

  return { listening, toggle };
}

export function speak(text: string) {
  if (!canSpeak) return;
  speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(text.replace(/₹\s?(\d[\d,]*)/g, "$1 rupees"));
  utterance.lang = "en-IN";
  speechSynthesis.speak(utterance);
}

export function stopSpeaking() {
  if (canSpeak) speechSynthesis.cancel();
}
