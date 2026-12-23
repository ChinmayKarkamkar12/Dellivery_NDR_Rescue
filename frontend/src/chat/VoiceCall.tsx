import { useEffect, useRef, useState } from "react";
import type { ChatMessage, Chip, Language } from "./api";
import { HTML_LANG } from "./i18n";

/** A phone call acted out in the browser: the assistant's messages are read aloud and the
 * customer answers with keypad digits, which send the same text a tap on the chip would.
 * No real call is placed. */
export function VoiceCall({
  messages,
  chips,
  language,
  disabled,
  onPick,
  onCall,
}: {
  messages: ChatMessage[];
  chips: Chip[];
  language: Language;
  disabled: boolean;
  onPick: (text: string) => void;
  /** Told when a call starts or ends, so the page can put its chips away. */
  onCall?: (on: boolean) => void;
}) {
  const [on, setOn] = useState(false);
  // The last message already read out, so a refresh doesn't repeat it.
  const spoken = useRef(0);
  const said = messages.filter((message) => message.sender !== "customer");

  useEffect(() => {
    if (!on) return;
    const fresh = said.filter((message) => message.id > spoken.current);
    for (const message of fresh) {
      const utterance = new SpeechSynthesisUtterance(message.text);
      utterance.lang = HTML_LANG[language];
      window.speechSynthesis.speak(utterance);
      spoken.current = message.id;
    }
  }, [on, said, language]);

  useEffect(() => () => window.speechSynthesis?.cancel(), []);

  useEffect(() => {
    if (!on || disabled) return;
    const press = (event: KeyboardEvent) => {
      // Digits typed into the message box are a message, not a key press on the call.
      if (event.target instanceof HTMLTextAreaElement || event.ctrlKey || event.metaKey) return;
      const chip = chips[Number(event.key) - 1];
      if (chip) onPick(chip.text);
    };
    window.addEventListener("keydown", press);
    return () => window.removeEventListener("keydown", press);
  }, [on, disabled, chips, onPick]);

  if (!("speechSynthesis" in window)) return null;

  function toggle() {
    if (on) window.speechSynthesis.cancel();
    // Start from the latest thing said, not the whole history.
    else spoken.current = (said.at(-2)?.id ?? 0);
    setOn(!on);
    onCall?.(!on);
  }

  return (
    <section
      aria-label="Voice call demo"
      className="border-t border-slate-200 bg-white px-3 py-2 text-sm dark:border-slate-800 dark:bg-slate-900"
    >
      <div className="flex items-center gap-2">
        <button
          type="button"
          aria-pressed={on}
          onClick={toggle}
          className="min-h-11 rounded-full border border-primary px-4 font-medium text-primary aria-pressed:bg-primary aria-pressed:text-white dark:text-teal-300"
        >
          {on ? "End call" : "📞 Try it as a voice call"}
        </button>
        {on && <p className="text-xs text-slate-500">Simulated in your browser. No call is made.</p>}
      </div>
      {on && chips.length > 0 && !disabled && (
        <ol aria-label="Keypad" className="mt-2 flex flex-wrap gap-2">
          {chips.slice(0, 9).map((chip, index) => (
            <li key={chip.text}>
              <button
                type="button"
                onClick={() => onPick(chip.text)}
                className="min-h-11 rounded-lg border border-slate-300 px-3 dark:border-slate-700"
              >
                <span className="mr-2 font-mono font-semibold">{index + 1}</span>
                {chip.label}
              </button>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
