import React, { useState } from "react";

interface MarkdownRendererProps {
  content: string;
}

function CodeBlock({ code, language }: { code: string; language: string }) {
  const [copied, setCopied] = useState(false);

  const handleCopy = () => {
    navigator.clipboard.writeText(code);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <div className="my-3 overflow-hidden rounded-xl border border-hairline bg-void text-xs shadow-sm">
      <div className="flex items-center justify-between border-b border-hairline bg-panelraised/70 px-4 py-2 font-mono text-[11px] text-inksoft">
        <span>{language || "code"}</span>
        <button
          type="button"
          onClick={handleCopy}
          className="flex items-center gap-1.5 rounded px-2 py-1 text-[11px] text-inksoft transition hover:bg-panel hover:text-ink"
        >
          {copied ? (
            <>
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                <path d="M20 6L9 17l-5-5" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
              <span className="text-success font-medium">Copied</span>
            </>
          ) : (
            <>
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <rect x="9" y="9" width="13" height="13" rx="2" ry="2" />
                <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
              </svg>
              <span>Copy</span>
            </>
          )}
        </button>
      </div>
      <pre className="overflow-x-auto p-4 font-mono text-[12px] leading-5 text-ink selection:bg-crimson/30">
        <code>{code}</code>
      </pre>
    </div>
  );
}

function renderFormattedText(text: string): React.ReactNode {
  // Parse inline elements: bold, italic, inline code
  const parts: React.ReactNode[] = [];
  const regex = /(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*)/g;
  let lastIdx = 0;
  let match: RegExpExecArray | null;

  while ((match = regex.exec(text)) !== null) {
    if (match.index > lastIdx) {
      parts.push(text.slice(lastIdx, match.index));
    }
    const token = match[0];
    if (token.startsWith("`") && token.endsWith("`")) {
      parts.push(
        <code
          key={match.index}
          className="rounded border border-hairline bg-panelraised px-1.5 py-0.5 font-mono text-[12px] text-crimson hover:text-crimsonhover"
        >
          {token.slice(1, -1)}
        </code>
      );
    } else if (token.startsWith("**") && token.endsWith("**")) {
      parts.push(
        <strong key={match.index} className="font-semibold text-ink">
          {token.slice(2, -2)}
        </strong>
      );
    } else if (token.startsWith("*") && token.endsWith("*")) {
      parts.push(
        <em key={match.index} className="italic text-inksoft">
          {token.slice(1, -1)}
        </em>
      );
    }
    lastIdx = regex.lastIndex;
  }

  if (lastIdx < text.length) {
    parts.push(text.slice(lastIdx));
  }

  return parts;
}

export default function MarkdownRenderer({ content }: MarkdownRendererProps) {
  if (!content) return null;

  // Split into code blocks and normal markdown segments
  const segments: React.ReactNode[] = [];
  const codeBlockRegex = /```(\w*)\n([\s\S]*?)```/g;
  let lastIdx = 0;
  let match: RegExpExecArray | null;

  while ((match = codeBlockRegex.exec(content)) !== null) {
    if (match.index > lastIdx) {
      segments.push(renderTextSegment(content.slice(lastIdx, match.index), lastIdx));
    }
    const language = match[1] || "";
    const code = match[2];
    segments.push(<CodeBlock key={match.index} language={language} code={code} />);
    lastIdx = codeBlockRegex.lastIndex;
  }

  if (lastIdx < content.length) {
    segments.push(renderTextSegment(content.slice(lastIdx), lastIdx));
  }

  return <div className="space-y-3 leading-relaxed text-ink text-[13px]">{segments}</div>;
}

function renderTextSegment(text: string, baseKey: number): React.ReactNode {
  const lines = text.split("\n");
  const elements: React.ReactNode[] = [];
  let currentList: { type: "ul" | "ol"; items: string[] } | null = null;

  const flushList = (key: string) => {
    if (!currentList) return;
    if (currentList.type === "ul") {
      elements.push(
        <ul key={key} className="my-2 space-y-1.5 pl-5 list-disc marker:text-crimson/80">
          {currentList.items.map((it, i) => (
            <li key={i} className="text-ink text-[13px] leading-6">
              {renderFormattedText(it)}
            </li>
          ))}
        </ul>
      );
    } else {
      elements.push(
        <ol key={key} className="my-2 space-y-1.5 pl-5 list-decimal marker:text-crimson/80">
          {currentList.items.map((it, i) => (
            <li key={i} className="text-ink text-[13px] leading-6">
              {renderFormattedText(it)}
            </li>
          ))}
        </ol>
      );
    }
    currentList = null;
  };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      flushList(`flush-${baseKey}-${i}`);
      continue;
    }

    // Headings
    if (trimmed.startsWith("### ")) {
      flushList(`flush-${baseKey}-${i}`);
      elements.push(
        <h4 key={`h3-${baseKey}-${i}`} className="mt-4 mb-2 text-[14px] font-semibold text-ink">
          {renderFormattedText(trimmed.slice(4))}
        </h4>
      );
      continue;
    }
    if (trimmed.startsWith("## ")) {
      flushList(`flush-${baseKey}-${i}`);
      elements.push(
        <h3 key={`h2-${baseKey}-${i}`} className="mt-5 mb-2.5 text-[15px] font-semibold text-ink">
          {renderFormattedText(trimmed.slice(3))}
        </h3>
      );
      continue;
    }
    if (trimmed.startsWith("# ")) {
      flushList(`flush-${baseKey}-${i}`);
      elements.push(
        <h2 key={`h1-${baseKey}-${i}`} className="mt-6 mb-3 text-[16px] font-bold text-ink">
          {renderFormattedText(trimmed.slice(2))}
        </h2>
      );
      continue;
    }

    // Unordered list item
    const ulMatch = line.match(/^\s*[-*•]\s+(.*)$/);
    if (ulMatch) {
      if (!currentList || currentList.type !== "ul") {
        flushList(`flush-${baseKey}-${i}`);
        currentList = { type: "ul", items: [] };
      }
      currentList.items.push(ulMatch[1]);
      continue;
    }

    // Ordered list item
    const olMatch = line.match(/^\s*\d+\.\s+(.*)$/);
    if (olMatch) {
      if (!currentList || currentList.type !== "ol") {
        flushList(`flush-${baseKey}-${i}`);
        currentList = { type: "ol", items: [] };
      }
      currentList.items.push(olMatch[1]);
      continue;
    }

    // Blockquote
    if (trimmed.startsWith("> ")) {
      flushList(`flush-${baseKey}-${i}`);
      elements.push(
        <blockquote
          key={`quote-${baseKey}-${i}`}
          className="my-3 border-l-2 border-crimson bg-crimsonsoft/20 px-3 py-2 text-inksoft italic rounded-r"
        >
          {renderFormattedText(trimmed.slice(2))}
        </blockquote>
      );
      continue;
    }

    // Normal paragraph line
    flushList(`flush-${baseKey}-${i}`);
    elements.push(
      <p key={`p-${baseKey}-${i}`} className="text-ink leading-6 text-[13px] whitespace-pre-wrap">
        {renderFormattedText(line)}
      </p>
    );
  }

  flushList(`flush-${baseKey}-end`);
  return <div key={baseKey}>{elements}</div>;
}
