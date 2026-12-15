import { useState } from "react";
import { ConversationSummary } from "../lib/api";

interface SidebarProps {
  activeId: string;
  onSelect: (id: string) => void;
  onNewChat: () => void;
  showWorkspace?: boolean;
  onToggleWorkspace?: () => void;
  conversations?: ConversationSummary[];
  activeConversationId?: string | null;
  onSelectConversation?: (id: string) => void;
  onRenameConversation?: (id: string, newTitle: string) => void;
  onDeleteConversation?: (id: string) => void;
}

const iconProps = {
  width: 16,
  height: 16,
  viewBox: "0 0 24 24",
  fill: "none",
  strokeWidth: 2,
  stroke: "currentColor",
};

export default function Sidebar({
  activeId,
  onSelect,
  onNewChat,
  showWorkspace,
  onToggleWorkspace,
  conversations = [],
  activeConversationId,
  onSelectConversation,
  onRenameConversation,
  onDeleteConversation,
}: SidebarProps) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editTitle, setEditTitle] = useState("");

  const startRename = (e: React.MouseEvent, id: string, currentTitle: string) => {
    e.stopPropagation();
    setEditingId(id);
    setEditTitle(currentTitle);
  };

  const handleRenameSubmit = (id: string) => {
    const trimmed = editTitle.trim();
    if (trimmed && onRenameConversation) {
      onRenameConversation(id, trimmed);
    }
    setEditingId(null);
  };

  const handleDelete = (e: React.MouseEvent, id: string) => {
    e.stopPropagation();
    if (window.confirm("Delete this conversation?")) {
      onDeleteConversation?.(id);
    }
  };

  return (
    <aside className="flex h-full w-64 flex-shrink-0 flex-col border-r border-hairline bg-panel select-none">
      {/* Header with Crimson Brand */}
      <div className="flex items-center justify-between px-5 py-4 border-b border-hairline/60">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-xl bg-crimson text-sm font-bold text-white shadow-sm shadow-crimson/30">
            L
          </div>
          <div>
            <div className="text-[14px] font-bold tracking-tight text-ink">
              Lita
            </div>
            <div className="text-[10px] text-inkfaint uppercase tracking-wider font-semibold">
              AI Assistant
            </div>
          </div>
        </div>
      </div>

      {/* Primary New Chat Action */}
      <div className="p-3">
        <button
          type="button"
          onClick={onNewChat}
          className="flex w-full items-center justify-center gap-2 rounded-xl bg-crimson px-4 py-2.5 text-[13px] font-semibold text-white shadow-sm shadow-crimson/25 transition-all hover:bg-crimsonhover active:scale-[0.99] focus:outline-none focus:ring-2 focus:ring-crimson/50"
        >
          <svg {...iconProps} strokeWidth={2.2}>
            <path d="M12 5v14M5 12h14" strokeLinecap="round" />
          </svg>
          <span>New conversation</span>
        </button>
      </div>

      {/* Primary Navigation */}
      <nav className="flex flex-col gap-1 px-3 py-1">
        <button
          type="button"
          onClick={() => onSelect("new-task")}
          className={`flex items-center gap-3 rounded-xl px-3.5 py-2 text-left text-[13px] font-medium transition-all ${
            activeId === "new-task" && !activeConversationId
              ? "bg-panelraised text-ink border border-hairline/80 shadow-sm"
              : "text-inksoft hover:bg-panelraised/50 hover:text-ink"
          }`}
        >
          <span className={activeId === "new-task" && !activeConversationId ? "text-crimson" : "text-inkfaint"}>
            <svg {...iconProps}>
              <path
                d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </span>
          <span>Assistant Chat</span>
        </button>

        <button
          type="button"
          onClick={() => onSelect("history")}
          className={`flex items-center gap-3 rounded-xl px-3.5 py-2 text-left text-[13px] font-medium transition-all ${
            activeId === "history"
              ? "bg-panelraised text-ink border border-hairline/80 shadow-sm"
              : "text-inksoft hover:bg-panelraised/50 hover:text-ink"
          }`}
        >
          <span className={activeId === "history" ? "text-crimson" : "text-inkfaint"}>
            <svg {...iconProps}>
              <circle cx="12" cy="12" r="10" />
              <polyline points="12 6 12 12 16 14" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </span>
          <span>Task History</span>
        </button>

        {onToggleWorkspace && (
          <button
            type="button"
            onClick={onToggleWorkspace}
            className={`flex items-center justify-between rounded-xl px-3.5 py-2 text-left text-[13px] font-medium transition-all ${
              showWorkspace
                ? "bg-panelraised/80 text-ink border border-hairline/60"
                : "text-inksoft hover:bg-panelraised/50 hover:text-ink"
            }`}
          >
            <div className="flex items-center gap-3">
              <span className={showWorkspace ? "text-crimson" : "text-inkfaint"}>
                <svg {...iconProps}>
                  <path
                    d="M4 6a2 2 0 0 1 2-2h4l2 2h6a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6Z"
                    strokeLinejoin="round"
                  />
                </svg>
              </span>
              <span>Workspace Details</span>
            </div>
            <span
              className={`h-2 w-2 rounded-full ${
                showWorkspace ? "bg-crimson" : "bg-hairline"
              }`}
            />
          </button>
        )}
      </nav>

      {/* Persistent Local Conversations List */}
      <div className="mt-3 flex min-h-0 flex-1 flex-col border-t border-hairline/60 px-3 pt-3">
        <div className="px-2 pb-1.5 text-[10px] font-semibold uppercase tracking-wider text-inkfaint">
          Saved Conversations ({conversations.length})
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto space-y-0.5 pr-1">
          {conversations.length === 0 ? (
            <div className="px-2 py-4 text-center text-[11px] text-inkfaint">
              No saved conversations yet.
            </div>
          ) : (
            conversations.map((conv) => {
              const isActive = activeConversationId === conv.conversationId;
              const isEditing = editingId === conv.conversationId;

              return (
                <div
                  key={conv.conversationId}
                  onClick={() => onSelectConversation?.(conv.conversationId)}
                  className={`group relative flex items-center justify-between rounded-xl px-3 py-2 text-[12px] font-medium transition cursor-pointer ${
                    isActive
                      ? "bg-panelraised text-ink border border-crimson/30 shadow-sm"
                      : "text-inksoft hover:bg-panelraised/50 hover:text-ink"
                  }`}
                >
                  <div className="flex items-center gap-2.5 min-w-0 flex-1">
                    <span className={isActive ? "text-crimson" : "text-inkfaint"}>
                      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                        <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
                      </svg>
                    </span>

                    {isEditing ? (
                      <input
                        type="text"
                        value={editTitle}
                        autoFocus
                        onClick={(e) => e.stopPropagation()}
                        onChange={(e) => setEditTitle(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") {
                            e.preventDefault();
                            handleRenameSubmit(conv.conversationId);
                          } else if (e.key === "Escape") {
                            setEditingId(null);
                          }
                        }}
                        onBlur={() => handleRenameSubmit(conv.conversationId)}
                        className="w-full rounded bg-void px-1.5 py-0.5 text-[12px] text-ink border border-crimson focus:outline-none"
                      />
                    ) : (
                      <span className="truncate text-[12px]" title={conv.title}>
                        {conv.title}
                      </span>
                    )}
                  </div>

                  {/* Actions (Rename / Delete) */}
                  {!isEditing && (
                    <div className="flex items-center gap-1 opacity-0 group-hover:opacity-100 transition-opacity ml-2 shrink-0">
                      <button
                        type="button"
                        onClick={(e) => startRename(e, conv.conversationId, conv.title)}
                        className="rounded p-1 text-inkfaint hover:text-ink hover:bg-void transition"
                        title="Rename conversation"
                      >
                        <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                          <path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7" />
                          <path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z" />
                        </svg>
                      </button>

                      <button
                        type="button"
                        onClick={(e) => handleDelete(e, conv.conversationId)}
                        className="rounded p-1 text-inkfaint hover:text-danger hover:bg-void transition"
                        title="Delete conversation"
                      >
                        <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                          <polyline points="3 6 5 6 21 6" />
                          <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
                        </svg>
                      </button>
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
      </div>

      {/* Footer Info: Local Ollama Model */}
      <div className="border-t border-hairline/80 p-4">
        <div className="rounded-xl border border-hairline bg-panelraised/60 p-3">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <span className="relative flex h-2 w-2">
                <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-success opacity-75"></span>
                <span className="relative inline-flex rounded-full h-2 w-2 bg-success"></span>
              </span>
              <span className="font-mono text-[11px] font-medium text-ink">
                qwen3:8b
              </span>
            </div>
            <span className="rounded bg-panel px-1.5 py-0.5 font-mono text-[10px] text-inkfaint border border-hairline">
              local
            </span>
          </div>
          <div className="mt-1.5 truncate font-mono text-[10px] text-inkfaint">
            workspace
          </div>
        </div>
      </div>
    </aside>
  );
}
