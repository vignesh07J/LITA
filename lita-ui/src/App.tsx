import { useEffect, useRef, useState } from "react";
import Sidebar from "./components/Sidebar";
import StatusBadge from "./components/StatusBadge";
import TaskComposer from "./components/TaskComposer";
import ActivityTimeline from "./components/ActivityTimeline";
import ApprovalDialog from "./components/ApprovalDialog";
import ProjectPanel from "./components/ProjectPanel";
import MarkdownRenderer from "./components/MarkdownRenderer";
import {
  DEFAULT_API_URL,
  HistoryItem,
  WebSocketLitaClient,
  LitaClient,
  ConversationSummary,
} from "./lib/api";
import {
  ActivityStep,
  ApprovalRequest,
  ChatMessage,
  ProjectInfo,
  RequirementView,
  TaskStatus,
} from "./types";

type HistoryStepDetail = {
  id?: number;
  tool?: string | null;
  kind?: string;
  reason?: string;
  summary?: string;
  success?: boolean;
  error_code?: string | null;
  changed_paths?: string[];
  arguments?: Record<string, unknown>;
  action?: {
    kind?: string;
    tool?: string | null;
    reason?: string;
    answer?: string | null;
    arguments?: Record<string, unknown>;
  };
  result?: {
    success?: boolean;
    summary?: string;
    error_code?: string | null;
    data?: Record<string, unknown>;
    changed_paths?: string[];
  };
  status?: string;
  duration_ms?: number;
  synthetic?: boolean;
};

type HistoryDetail = {
  task_id?: string;
  task?: string;
  status?: string;
  created_at?: string;
  completed_at?: string | null;
  error?: string | null;
  result?: {
    task?: string;
    status?: string;
    steps?: HistoryStepDetail[];
    changed_paths?: string[];
    validation_required?: boolean;
    validated?: boolean;
    final_answer?: string | null;
    failure_reason?: string | null;
    requirements?: unknown;
  } | null;
  events?: Array<Record<string, unknown>>;
};

function createClient(): LitaClient {
  return new WebSocketLitaClient();
}

const SUGGESTIONS = [
  {
    title: "Explain TCP simply",
    desc: "Understand Transmission Control Protocol in plain English",
    prompt: "What is TCP? Explain it simply.",
  },
  {
    title: "Compare TCP vs UDP",
    desc: "Key differences, tradeoffs, and common use cases",
    prompt: "Explain the main differences between TCP and UDP with examples.",
  },
  {
    title: "Inspect workspace structure",
    desc: "Examine project files, directories, and configuration",
    prompt: "Inspect the workspace files and give me a high-level overview of the project.",
  },
  {
    title: "Check project tests",
    desc: "Run Python tests and report the test status",
    prompt: "Run the Python test suite in the workspace and report the verification results.",
  },
];

export default function App() {
  const [activeNav, setActiveNav] = useState("new-task");
  const [status, setStatus] = useState<TaskStatus>("idle");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [steps, setSteps] = useState<ActivityStep[]>([]);
  const [requirements, setRequirements] = useState<RequirementView[]>([]);
  const [project, setProject] = useState<ProjectInfo | null>(null);
  const [pendingApproval, setPendingApproval] = useState<ApprovalRequest | null>(null);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [showWorkspace, setShowWorkspace] = useState(false);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);

  // Task history state
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [selectedHistory, setSelectedHistory] = useState<HistoryItem | null>(null);
  const [historyDetail, setHistoryDetail] = useState<HistoryDetail | null>(null);
  const [historyDetailLoading, setHistoryDetailLoading] = useState(false);
  const [historyDetailError, setHistoryDetailError] = useState<string | null>(null);

  const clientRef = useRef<LitaClient | null>(null);
  const activeAsstIdRef = useRef<string | null>(null);
  const chatScrollRef = useRef<HTMLDivElement>(null);
  const userScrolledUpRef = useRef<boolean>(false);

  const scrollToBottom = (force = false) => {
    if (!chatScrollRef.current) return;
    if (force || !userScrolledUpRef.current) {
      chatScrollRef.current.scrollTo({
        top: chatScrollRef.current.scrollHeight,
        behavior: "smooth",
      });
    }
  };

  const handleScroll = () => {
    if (!chatScrollRef.current) return;
    const { scrollTop, scrollHeight, clientHeight } = chatScrollRef.current;
    // User is near bottom if within 100px
    const isAtBottom = scrollHeight - scrollTop - clientHeight < 100;
    userScrolledUpRef.current = !isAtBottom;
  };

  const refreshConversations = async () => {
    const client = clientRef.current;
    if (!client) return;
    try {
      const items = await client.getConversations();
      setConversations(items);
    } catch (error) {
      console.error("Failed to load conversations:", error);
    }
  };

  const refreshHistory = async () => {
    const client = clientRef.current;
    if (!client) return;

    setHistoryLoading(true);
    setHistoryError(null);
    try {
      const items = await client.getHistory();
      setHistory(items);
    } catch (error) {
      setHistoryError(
        error instanceof Error ? error.message : "Failed to load task history."
      );
    } finally {
      setHistoryLoading(false);
    }
  };

  const loadHistoryDetail = async (item: HistoryItem) => {
    setSelectedHistory(item);
    setHistoryDetail(null);
    setHistoryDetailLoading(true);
    setHistoryDetailError(null);

    try {
      const response = await fetch(
        `${DEFAULT_API_URL}/history/${encodeURIComponent(item.taskId)}`
      );
      if (!response.ok) {
        throw new Error(`Failed to load task details (${response.status}).`);
      }
      const detail = (await response.json()) as HistoryDetail;
      setHistoryDetail(detail);
    } catch (error) {
      setHistoryDetailError(
        error instanceof Error ? error.message : "Failed to load task details."
      );
    } finally {
      setHistoryDetailLoading(false);
    }
  };

  useEffect(() => {
    const client = createClient();
    clientRef.current = client;

    client.connect({
      onStep: (step) => {
        setSteps((prev) => [...prev, step]);

        // Attach step to the active assistant message if running
        const targetId = activeAsstIdRef.current;
        setMessages((prev) => {
          const hasTarget = targetId ? prev.some((m) => m.id === targetId) : false;
          if (hasTarget) {
            return prev.map((msg) =>
              msg.id === targetId
                ? { ...msg, steps: [...(msg.steps || []), step] }
                : msg
            );
          }
          const lastAsstIdx = prev.map((m) => m.role).lastIndexOf("assistant");
          if (lastAsstIdx !== -1 && prev[lastAsstIdx].status !== "completed") {
            return prev.map((msg, idx) =>
              idx === lastAsstIdx
                ? { ...msg, steps: [...(msg.steps || []), step] }
                : msg
            );
          }
          return prev;
        });
        scrollToBottom();
      },

      onRequirements: (reqs) => {
        setRequirements(reqs);
      },

      onApprovalRequest: (request) => {
        setPendingApproval(request);
      },

      onStatus: (nextStatus) => {
        setStatus(nextStatus);
        const targetId = activeAsstIdRef.current;
        setMessages((prev) => {
          const hasTarget = targetId ? prev.some((m) => m.id === targetId) : false;
          if (hasTarget) {
            return prev.map((msg) =>
              msg.id === targetId
                ? { ...msg, status: nextStatus }
                : msg
            );
          }
          const lastAsstIdx = prev.map((m) => m.role).lastIndexOf("assistant");
          if (lastAsstIdx !== -1 && prev[lastAsstIdx].status !== "completed") {
            return prev.map((msg, idx) =>
              idx === lastAsstIdx
                ? { ...msg, status: nextStatus }
                : msg
            );
          }
          return prev;
        });
      },

      onDone: async (nextStatus, answer) => {
        setStatus(nextStatus);
        setPendingApproval(null);

        // Capture targetId before resetting ref to avoid closure race conditions
        const targetId = activeAsstIdRef.current;
        activeAsstIdRef.current = null;

        const effectiveAnswer =
          nextStatus === "completed"
            ? (answer && answer.trim() ? answer.trim() : "Task completed.")
            : (answer || "");

        setMessages((prev) => {
          const hasTarget = targetId ? prev.some((m) => m.id === targetId) : false;
          if (hasTarget) {
            return prev.map((msg) =>
              msg.id === targetId
                ? {
                    ...msg,
                    status: nextStatus,
                    content:
                      nextStatus === "completed"
                        ? effectiveAnswer
                        : msg.content || effectiveAnswer,
                    error:
                      nextStatus === "failed"
                        ? effectiveAnswer || "Task execution failed."
                        : null,
                  }
                : msg
            );
          }

          // Robust fallback: update the last assistant message so it never stays stuck on Thinking
          const lastAsstIdx = prev.map((m) => m.role).lastIndexOf("assistant");
          if (lastAsstIdx !== -1) {
            return prev.map((msg, idx) =>
              idx === lastAsstIdx
                ? {
                    ...msg,
                    status: nextStatus,
                    content:
                      nextStatus === "completed"
                        ? effectiveAnswer
                        : msg.content || effectiveAnswer,
                    error:
                      nextStatus === "failed"
                        ? effectiveAnswer || "Task execution failed."
                        : null,
                  }
                : msg
            );
          }

          return prev;
        });

        userScrolledUpRef.current = false;
        scrollToBottom(true);
        await refreshHistory();
        await refreshConversations();
      },
    });

    client
      .getProject()
      .then(setProject)
      .catch((error) => console.error("Failed to load project:", error));

    void refreshHistory();
    void refreshConversations();

    return () => {
      client.disconnect();
    };
  }, []);

  const isRunning =
    (status !== "idle" &&
      status !== "completed" &&
      status !== "failed" &&
      status !== "blocked" &&
      status !== "cancelled") ||
    pendingApproval !== null;

  const isCancelling = status === "cancelling";

  const handleRunTask = (task: string) => {
    const trimmedTask = task.trim();
    if (!trimmedTask) return;

    const activeConvId = conversationId ?? `conv-${Date.now()}`;
    if (!conversationId) {
      setConversationId(activeConvId);
    }

    const timestamp = new Date().toLocaleTimeString();
    const userMsg: ChatMessage = {
      id: `usr-${Date.now()}`,
      role: "user",
      content: trimmedTask,
      timestamp,
    };

    const asstId = `asst-${Date.now() + 1}`;
    activeAsstIdRef.current = asstId;
    const asstMsg: ChatMessage = {
      id: asstId,
      role: "assistant",
      content: "",
      timestamp,
      status: "planning",
      steps: [],
    };

    setActiveNav("new-task");
    setSelectedHistory(null);
    setHistoryDetail(null);
    setSteps([]);
    setPendingApproval(null);
    setStatus("planning");

    setMessages((prev) => [...prev, userMsg, asstMsg]);
    userScrolledUpRef.current = false;
    setTimeout(() => scrollToBottom(true), 50);

    clientRef.current?.startTask(trimmedTask, activeConvId);
  };

  const handleNewConversation = () => {
    if (isRunning) return;
    setConversationId(null);
    setMessages([]);
    setSteps([]);
    setRequirements([]);
    setStatus("idle");
    setSelectedHistory(null);
    setHistoryDetail(null);
    activeAsstIdRef.current = null;
    void refreshConversations();
  };

  const handleSelectConversation = async (selectedId: string) => {
    if (isRunning) return;
    const client = clientRef.current;
    if (!client) return;

    try {
      const detail = await client.getConversation(selectedId);
      setConversationId(detail.conversationId);
      const chatMsgs: ChatMessage[] = detail.messages.map((m, idx) => ({
        id: `conv-msg-${idx}-${Date.now()}`,
        role: m.role,
        content: m.content,
        timestamp: "",
        status: "completed",
      }));
      setMessages(chatMsgs);
      setActiveNav("new-task");
      setSteps([]);
      setStatus("idle");
      userScrolledUpRef.current = false;
      setTimeout(() => scrollToBottom(true), 50);
    } catch (error) {
      console.error("Failed to open conversation:", error);
    }
  };

  const handleRenameConversation = async (targetId: string, newTitle: string) => {
    const client = clientRef.current;
    if (!client) return;
    try {
      await client.renameConversation(targetId, newTitle);
      await refreshConversations();
    } catch (error) {
      console.error("Failed to rename conversation:", error);
    }
  };

  const handleDeleteConversation = async (targetId: string) => {
    const client = clientRef.current;
    if (!client) return;
    try {
      await client.deleteConversation(targetId);
      if (conversationId === targetId) {
        handleNewConversation();
      }
      await refreshConversations();
    } catch (error) {
      console.error("Failed to delete conversation:", error);
    }
  };

  const handleNavSelect = (id: string) => {
    setActiveNav(id);
    if (id === "new-task" && !isRunning && messages.length > 0) {
      // Switching to chat nav
    }
  };

  const handleCancelTask = () => {
    if (!isRunning || isCancelling) return;
    setPendingApproval(null);
    clientRef.current?.cancelTask();
  };

  const handleApprovalResponse = (approved: boolean) => {
    if (!pendingApproval) return;
    clientRef.current?.respondToApproval(pendingApproval.id, approved);
    setPendingApproval(null);
  };

  const handleHistorySelect = (item: HistoryItem) => {
    setActiveNav("history");
    setStatus(item.status);
    if (item.conversationId) {
      setConversationId(item.conversationId);
    }
    void loadHistoryDetail(item);
  };

  const handleHistoryBack = () => {
    setSelectedHistory(null);
    setHistoryDetail(null);
    setHistoryDetailError(null);
  };

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-void text-ink font-sans">
      {/* Sidebar with Black & Crimson styling and persistent conversations */}
      <Sidebar
        activeId={activeNav}
        onSelect={handleNavSelect}
        onNewChat={handleNewConversation}
        showWorkspace={showWorkspace}
        onToggleWorkspace={() => setShowWorkspace((prev) => !prev)}
        conversations={conversations}
        activeConversationId={conversationId}
        onSelectConversation={handleSelectConversation}
        onRenameConversation={handleRenameConversation}
        onDeleteConversation={handleDeleteConversation}
      />

      {/* Main Content Area */}
      <main className="flex min-w-0 flex-1 flex-col bg-void relative">
        {activeNav === "history" ? (
          /* History View */
          <section className="flex min-h-0 flex-1 flex-col">
            <header className="flex flex-shrink-0 items-center justify-between border-b border-hairline bg-panel/90 px-6 py-3.5 backdrop-blur">
              <div>
                <div className="text-[14px] font-semibold text-ink">
                  {selectedHistory ? "Task Inspection" : "Conversation & Task History"}
                </div>
                <div className="text-[11px] text-inkfaint mt-0.5">
                  {selectedHistory
                    ? `Task ID: ${selectedHistory.taskId}`
                    : "Review past conversations, queries, and execution details"}
                </div>
              </div>

              <div className="flex items-center gap-2.5">
                {selectedHistory && (
                  <button
                    type="button"
                    onClick={handleHistoryBack}
                    className="rounded-xl border border-hairline bg-panelraised px-3.5 py-1.5 text-[12px] font-medium text-ink transition hover:bg-panelraised/70 active:scale-[0.98]"
                  >
                    Back to list
                  </button>
                )}

                <button
                  type="button"
                  onClick={() => {
                    if (selectedHistory) {
                      void loadHistoryDetail(selectedHistory);
                    } else {
                      void refreshHistory();
                    }
                  }}
                  disabled={historyLoading || historyDetailLoading}
                  className="rounded-xl border border-hairline bg-panelraised px-3.5 py-1.5 text-[12px] font-medium text-ink transition hover:bg-panelraised/70 disabled:opacity-50"
                >
                  {historyLoading || historyDetailLoading ? "Loading…" : "Refresh"}
                </button>

                <StatusBadge status={status} />
              </div>
            </header>

            <div className="min-h-0 flex-1 overflow-y-auto px-6 py-6">
              <div className="mx-auto max-w-4xl">
                {selectedHistory ? (
                  <div className="space-y-4">
                    {/* Selected Task Summary */}
                    <div className="rounded-2xl border border-hairline bg-panel p-5 shadow-sm">
                      <div className="flex items-start justify-between gap-4">
                        <div className="min-w-0 flex-1">
                          <div className="text-[11px] font-semibold uppercase tracking-wider text-crimson">
                            Request Prompt
                          </div>
                          <div className="mt-1.5 text-[14px] font-medium leading-relaxed text-ink">
                            {selectedHistory.task}
                          </div>
                        </div>
                        <StatusBadge status={selectedHistory.status} />
                      </div>

                      <div className="mt-4 grid gap-3 sm:grid-cols-2 text-[12px]">
                        <div className="rounded-xl border border-hairline bg-panelraised p-3">
                          <div className="text-[10px] uppercase font-semibold text-inkfaint">Started</div>
                          <div className="mt-1 text-inksoft font-mono text-[11px]">
                            {new Date(selectedHistory.createdAt).toLocaleString()}
                          </div>
                        </div>
                        <div className="rounded-xl border border-hairline bg-panelraised p-3">
                          <div className="text-[10px] uppercase font-semibold text-inkfaint">Completed</div>
                          <div className="mt-1 text-inksoft font-mono text-[11px]">
                            {selectedHistory.completedAt
                              ? new Date(selectedHistory.completedAt).toLocaleString()
                              : "Not recorded"}
                          </div>
                        </div>
                      </div>
                    </div>

                    {historyDetailLoading ? (
                      <div className="rounded-2xl border border-hairline bg-panel p-10 text-center text-inksoft text-[13px]">
                        Loading execution details…
                      </div>
                    ) : historyDetailError ? (
                      <div className="rounded-2xl border border-danger/30 bg-dangersoft/30 p-6 text-center text-danger text-[13px]">
                        {historyDetailError}
                      </div>
                    ) : (
                      <>
                        {/* Final Answer */}
                        {selectedHistory.finalAnswer && (
                          <div className="rounded-2xl border border-hairline bg-panel p-5 shadow-sm">
                            <div className="text-[11px] font-semibold uppercase tracking-wider text-crimson mb-2">
                              Assistant Response
                            </div>
                            <div className="rounded-xl border border-hairline bg-void/60 p-4">
                              <MarkdownRenderer content={selectedHistory.finalAnswer} />
                            </div>
                          </div>
                        )}

                        {/* Execution Steps */}
                        {historyDetail?.result?.steps && historyDetail.result.steps.length > 0 && (
                          <div className="rounded-2xl border border-hairline bg-panel p-5 shadow-sm">
                            <div className="text-[11px] font-semibold uppercase tracking-wider text-inksoft mb-3">
                              Recorded Activity Steps ({historyDetail.result.steps.length})
                            </div>
                            <div className="overflow-hidden rounded-xl border border-hairline bg-void/40">
                              <ActivityTimeline
                                steps={historyDetail.result.steps.map((st, idx) => ({
                                  id: st.id ?? idx,
                                  kind: (st.kind as any) ?? "complete",
                                  tool: st.tool ?? null,
                                  label: st.action?.reason || st.summary || "Step",
                                  detail: st.summary || "",
                                  status: (st.status as TaskStatus) ?? "completed",
                                  timestamp: "",
                                }))}
                              />
                            </div>
                          </div>
                        )}
                      </>
                    )}
                  </div>
                ) : history.length === 0 ? (
                  <div className="rounded-2xl border border-dashed border-hairline bg-panel/40 p-12 text-center text-inksoft">
                    No task history recorded yet. Start a conversation to see past requests here.
                  </div>
                ) : (
                  <div className="space-y-3">
                    {history.map((item) => (
                      <button
                        key={item.taskId}
                        type="button"
                        onClick={() => handleHistorySelect(item)}
                        className="flex w-full flex-col rounded-2xl border border-hairline bg-panel p-4 text-left transition hover:border-crimson/40 hover:bg-panelraised/70 active:scale-[0.99]"
                      >
                        <div className="flex items-start justify-between gap-3">
                          <div className="min-w-0 flex-1">
                            <div className="text-[13px] font-semibold text-ink truncate">
                              {item.task}
                            </div>
                            <div className="mt-1 text-[11px] text-inkfaint">
                              {new Date(item.createdAt).toLocaleString()}
                            </div>
                          </div>
                          <StatusBadge status={item.status} />
                        </div>

                        {item.finalAnswer && (
                          <div className="mt-3 line-clamp-2 rounded-lg border border-hairline/80 bg-panelraised/40 px-3 py-1.5 text-[12px] leading-5 text-inksoft font-mono">
                            {item.finalAnswer}
                          </div>
                        )}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </section>
        ) : (
          /* Conversational Assistant View */
          <section className="flex min-h-0 flex-1 flex-col">
            {/* Minimal Header */}
            <header className="flex flex-shrink-0 items-center justify-between border-b border-hairline bg-panel/85 px-6 py-3.5 backdrop-blur z-10">
              <div className="flex items-center gap-3">
                <div className="flex h-8 w-8 items-center justify-center rounded-xl bg-crimson/15 text-crimson border border-crimson/30 text-xs font-bold">
                  AI
                </div>
                <div>
                  <div className="flex items-center gap-2">
                    <span className="text-[13px] font-bold text-ink">
                      {conversationId ? "Current Conversation" : "New Chat"}
                    </span>
                    {conversationId && (
                      <span className="rounded-full bg-crimsonsoft text-crimson border border-crimson/30 px-2 py-0.5 text-[10px] font-mono font-medium">
                        active session
                      </span>
                    )}
                  </div>
                  <div className="text-[11px] text-inkfaint">
                    Local-first autonomous coding and reasoning assistant
                  </div>
                </div>
              </div>

              <div className="flex items-center gap-2">
                {conversationId && (
                  <button
                    type="button"
                    onClick={handleNewConversation}
                    disabled={isRunning || isCancelling}
                    className="flex items-center gap-1.5 rounded-xl border border-hairline bg-panelraised px-3 py-1.5 text-[12px] font-medium text-ink transition hover:bg-panelraised/70 active:scale-[0.98] disabled:opacity-50"
                    title="Start fresh without previous conversation history"
                  >
                    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                      <path d="M12 5v14M5 12h14" strokeLinecap="round" />
                    </svg>
                    <span>New chat</span>
                  </button>
                )}

                <button
                  type="button"
                  onClick={() => setShowWorkspace((prev) => !prev)}
                  className={`flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-[12px] font-medium transition ${
                    showWorkspace
                      ? "border-crimson/40 bg-crimsonsoft text-crimson"
                      : "border-hairline bg-panelraised text-ink hover:bg-panelraised/70"
                  }`}
                  title="Toggle Workspace Inspector"
                >
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <path d="M4 6a2 2 0 0 1 2-2h4l2 2h6a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6Z" strokeLinejoin="round" />
                  </svg>
                  <span>Inspector</span>
                </button>

                <StatusBadge status={status} />
              </div>
            </header>

            {/* Scrollable Conversation Stream */}
            <div
              ref={chatScrollRef}
              onScroll={handleScroll}
              className="min-h-0 flex-1 overflow-y-auto px-4 py-6 scroll-smooth"
            >
              <div className="mx-auto w-full max-w-4xl space-y-6">
                {messages.length === 0 ? (
                  /* Welcome / Empty State Screen */
                  <div className="flex flex-col items-center justify-center py-12 px-4 text-center">
                    <div className="relative mb-6">
                      <div className="flex h-16 w-16 items-center justify-center rounded-3xl bg-crimson text-2xl font-black text-white shadow-xl shadow-crimson/25 ring-8 ring-crimson/10">
                        L
                      </div>
                    </div>

                    <h1 className="text-[20px] font-bold tracking-tight text-ink sm:text-[22px]">
                      How can I help you today?
                    </h1>
                    <p className="mt-2 max-w-lg text-[13px] leading-relaxed text-inksoft">
                      Ask technical questions, request project modifications, or run validations in your workspace.
                    </p>

                    {/* Quick Suggestion Pills */}
                    <div className="mt-8 grid w-full max-w-2xl grid-cols-1 gap-3 sm:grid-cols-2 text-left">
                      {SUGGESTIONS.map((item, idx) => (
                        <button
                          key={idx}
                          type="button"
                          onClick={() => handleRunTask(item.prompt)}
                          className="group relative flex flex-col justify-between rounded-2xl border border-hairline bg-panel/70 p-4 transition-all hover:border-crimson/50 hover:bg-panelraised hover:shadow-md hover:shadow-black/20 text-left active:scale-[0.99]"
                        >
                          <div>
                            <div className="text-[13px] font-semibold text-ink group-hover:text-crimson transition-colors">
                              {item.title}
                            </div>
                            <div className="mt-1 text-[11px] leading-5 text-inkfaint">
                              {item.desc}
                            </div>
                          </div>
                          <div className="mt-3 flex items-center gap-1 text-[11px] font-medium text-inksoft group-hover:text-crimson">
                            <span>Ask Lita</span>
                            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                              <path d="M5 12h14M12 5l7 7-7 7" strokeLinecap="round" strokeLinejoin="round" />
                            </svg>
                          </div>
                        </button>
                      ))}
                    </div>
                  </div>
                ) : (
                  /* Message Thread */
                  <div className="space-y-6">
                    {messages.map((msg) => (
                      <div key={msg.id} className="space-y-2">
                        {msg.role === "user" ? (
                          /* User Turn */
                          <div className="flex justify-end">
                            <div className="max-w-2xl rounded-2xl border border-hairline/90 bg-panelraised px-5 py-3.5 shadow-sm">
                              <div className="flex items-center justify-between gap-4 mb-1">
                                <span className="text-[11px] font-semibold uppercase tracking-wider text-inksoft">
                                  You
                                </span>
                                <span className="text-[10px] text-inkfaint font-mono">
                                  {msg.timestamp}
                                </span>
                              </div>
                              <div className="text-[13px] leading-relaxed text-ink whitespace-pre-wrap select-text">
                                {msg.content}
                              </div>
                            </div>
                          </div>
                        ) : (
                          /* Assistant Turn */
                          <div className="flex items-start gap-3.5">
                            <div className="flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-xl bg-crimson text-xs font-bold text-white shadow-sm shadow-crimson/30">
                              L
                            </div>

                            <div className="min-w-0 flex-1 rounded-2xl border border-hairline bg-panel p-5 shadow-sm">
                              <div className="flex items-center justify-between gap-3 mb-3 border-b border-hairline/60 pb-2.5">
                                <div className="flex items-center gap-2">
                                  <span className="text-[13px] font-bold text-ink">
                                    Lita
                                  </span>
                                  {msg.status && (
                                    <StatusBadge status={msg.status} />
                                  )}
                                </div>
                                <span className="text-[10px] text-inkfaint font-mono">
                                  {msg.timestamp}
                                </span>
                              </div>

                              {/* Assistant Body */}
                              {msg.status === "planning" && !msg.content && !msg.error ? (
                                /* Thinking / Loading indicator */
                                <div className="flex items-center gap-3 py-3 text-inksoft text-[13px]">
                                  <div className="flex space-x-1.5">
                                    <div className="h-2 w-2 rounded-full bg-crimson animate-bounce [animation-delay:-0.3s]" />
                                    <div className="h-2 w-2 rounded-full bg-crimson animate-bounce [animation-delay:-0.15s]" />
                                    <div className="h-2 w-2 rounded-full bg-crimson animate-bounce" />
                                  </div>
                                  <span className="text-[12px] text-inkfaint font-medium">
                                    Lita is thinking…
                                  </span>
                                </div>
                              ) : msg.error ? (
                                /* Error Card */
                                <div className="rounded-xl border border-danger/30 bg-dangersoft/20 p-4">
                                  <div className="flex items-center gap-2 text-danger text-[13px] font-semibold">
                                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                                      <circle cx="12" cy="12" r="10" />
                                      <line x1="12" y1="8" x2="12" y2="12" />
                                      <line x1="12" y1="16" x2="12.01" y2="16" />
                                    </svg>
                                    <span>Generation issue</span>
                                  </div>
                                  <div className="mt-1 text-[12px] text-inksoft leading-relaxed">
                                    {msg.error}
                                  </div>
                                </div>
                              ) : (
                                /* Main Assistant Response formatted via MarkdownRenderer */
                                <div className="text-ink leading-relaxed">
                                  <MarkdownRenderer content={msg.content} />
                                </div>
                              )}

                              {/* Collapsible Execution Evidence (for tasks that performed tool steps) */}
                              {msg.steps && msg.steps.length > 0 && (
                                <details className="group mt-4 rounded-xl border border-hairline bg-void/50 overflow-hidden">
                                  <summary className="flex cursor-pointer items-center justify-between px-3.5 py-2 text-[11px] font-semibold uppercase tracking-wider text-inksoft hover:text-ink marker:content-none transition">
                                    <div className="flex items-center gap-2">
                                      <span className="h-1.5 w-1.5 rounded-full bg-crimson" />
                                      <span>Execution Activity ({msg.steps.length} steps)</span>
                                    </div>
                                    <span className="text-[10px] text-crimson group-open:hidden">
                                      View details
                                    </span>
                                    <span className="text-[10px] text-inkfaint hidden group-open:inline">
                                      Hide details
                                    </span>
                                  </summary>
                                  <div className="border-t border-hairline p-2 bg-void/70">
                                    <ActivityTimeline steps={msg.steps} />
                                  </div>
                                </details>
                              )}
                            </div>
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>

            {/* Bottom Floating Composer */}
            <div className="p-4 bg-void/90 border-t border-hairline/80 backdrop-blur z-10">
              <div className="mx-auto max-w-4xl">
                <TaskComposer
                  disabled={isRunning || isCancelling}
                  isRunning={isRunning}
                  onCancel={handleCancelTask}
                  onSubmit={handleRunTask}
                />
              </div>
            </div>
          </section>
        )}
      </main>

      {/* Collapsible / Responsive Project & Workspace Inspector Panel */}
      {showWorkspace && activeNav !== "history" && (
        <ProjectPanel project={project} requirements={requirements} />
      )}

      {/* Security Approval Dialog Modal */}
      {pendingApproval && (
        <ApprovalDialog
          request={pendingApproval}
          onRespond={handleApprovalResponse}
        />
      )}
    </div>
  );
}
