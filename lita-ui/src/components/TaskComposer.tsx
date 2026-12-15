import { useRef, useEffect, useState } from "react";

interface TaskComposerProps {
  disabled: boolean;
  isRunning?: boolean;
  onCancel?: () => void;
  onSubmit: (task: string) => void;
  placeholder?: string;
}

export default function TaskComposer({
  disabled,
  isRunning,
  onCancel,
  onSubmit,
  placeholder = "Ask a question, request code changes, or ask Lita to inspect and test...",
}: TaskComposerProps) {
  const [value, setValue] = useState("");
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  const handleSubmit = () => {
    const trimmed = value.trim();
    if (!trimmed || disabled) return;
    onSubmit(trimmed);
    setValue("");
    if (textareaRef.current) {
      textareaRef.current.style.height = "auto";
    }
  };

  const handleInput = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    setValue(e.target.value);
    // Auto-adjust height up to 180px
    const el = e.target;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 180)}px`;
  };

  useEffect(() => {
    if (!disabled && textareaRef.current) {
      textareaRef.current.focus();
    }
  }, [disabled]);

  return (
    <div className="relative rounded-2xl border border-hairline bg-panelraised p-3 shadow-lg shadow-black/20 focus-within:border-crimson/50 focus-within:ring-1 focus-within:ring-crimson/30 transition-all">
      <textarea
        ref={textareaRef}
        value={value}
        onChange={handleInput}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            handleSubmit();
          }
        }}
        disabled={disabled}
        rows={2}
        placeholder={placeholder}
        className="w-full resize-none bg-transparent px-2 py-1 text-[13px] leading-relaxed text-ink placeholder:text-inkfaint focus:outline-none disabled:opacity-50"
      />

      <div className="mt-2 flex items-center justify-between border-t border-hairline/60 pt-2.5">
        <div className="flex items-center gap-2 text-[11px] text-inkfaint select-none">
          <span><kbd className="rounded bg-panel px-1.5 py-0.5 text-[10px] font-mono border border-hairline text-inksoft">Enter</kbd> to send</span>
          <span>·</span>
          <span><kbd className="rounded bg-panel px-1.5 py-0.5 text-[10px] font-mono border border-hairline text-inksoft">Shift+Enter</kbd> for newline</span>
        </div>

        <div className="flex items-center gap-2">
          {isRunning && onCancel ? (
            <button
              type="button"
              onClick={onCancel}
              className="flex items-center gap-1.5 rounded-xl border border-danger/40 bg-dangersoft px-3.5 py-1.5 text-[12px] font-semibold text-danger transition hover:bg-dangersoft/80 hover:border-danger/60 focus:outline-none"
            >
              <span className="h-2 w-2 rounded-full bg-danger animate-pulse" />
              <span>Stop</span>
            </button>
          ) : (
            <button
              type="button"
              onClick={handleSubmit}
              disabled={disabled || !value.trim()}
              className="flex items-center gap-1.5 rounded-xl bg-crimson px-4 py-2 text-[12px] font-semibold text-white shadow-sm shadow-crimson/30 transition-all hover:bg-crimsonhover active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-30 disabled:hover:bg-crimson focus:outline-none focus:ring-2 focus:ring-crimson/40"
            >
              <span>Send</span>
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                <line x1="22" y1="2" x2="11" y2="13" strokeLinecap="round" strokeLinejoin="round" />
                <polygon points="22 2 15 22 11 13 2 9 22 2" strokeLinejoin="round" />
              </svg>
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
