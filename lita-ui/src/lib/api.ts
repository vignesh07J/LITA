import {
  ActivityStep,
  ApprovalRequest,
  ProjectInfo,
  RequirementView,
  TaskStatus,
  StepKind,
} from "../types";

export interface ConversationSummary {
  conversationId: string;
  title: string;
  createdAt: string;
  updatedAt: string;
  messageCount: number;
}

export interface ConversationDetail {
  conversationId: string;
  title: string;
  createdAt: string;
  updatedAt: string;
  messages: Array<{
    role: "user" | "assistant";
    content: string;
  }>;
}

export interface HistoryItem {
  taskId: string;
  task: string;
  status: TaskStatus;
  createdAt: string;
  completedAt: string | null;
  finalAnswer: string;
  error: string | null;
  conversationId?: string | null;
}

export interface LitaClientEvents {
  onStep: (step: ActivityStep) => void;
  onRequirements: (requirements: RequirementView[]) => void;
  onApprovalRequest: (request: ApprovalRequest) => void;
  onStatus: (status: TaskStatus) => void;
  onDone: (status: TaskStatus, finalAnswer: string) => void;
}

export interface LitaClient {
  connect(events: LitaClientEvents): void;
  startTask(task: string, conversationId?: string): void;
  cancelTask(): void;
  respondToApproval(id: string, approved: boolean): void;
  getHistory(): Promise<HistoryItem[]>;
  getProject(): Promise<ProjectInfo>;
  getConversations(): Promise<ConversationSummary[]>;
  getConversation(conversationId: string): Promise<ConversationDetail>;
  renameConversation(conversationId: string, title: string): Promise<void>;
  deleteConversation(conversationId: string): Promise<void>;
  disconnect(): void;
}

function inferStepKind(
  tool: string | null,
  eventType: string,
): StepKind {
  const normalized = (tool ?? "").toLowerCase();

  if (
    eventType === "validation_started" ||
    eventType === "validation_completed"
  ) {
    return normalized.includes("test")
      ? "test"
      : "validate";
  }

  if (eventType === "task_completed") {
    return "complete";
  }

  if (
    eventType === "task_cancelled" ||
    eventType === "task_failed"
  ) {
    return "failed";
  }

  if (eventType === "task_blocked") {
    return "blocked";
  }

  if (
    eventType === "action_blocked" ||
    eventType.includes("blocked")
  ) {
    return "blocked";
  }

  if (normalized === "read_file") {
    return "read";
  }

  if (normalized === "list_files") {
    return "list";
  }

  if (normalized === "edit_file") {
    return "edit";
  }

  if (normalized === "create_file") {
    return "create";
  }

  if (normalized === "delete_file") {
    return "edit";
  }

  if (normalized === "run_terminal") {
    return "test";
  }

  return eventType === "action_proposed"
    ? "planning"
    : "planning";
}

function formatLabel(
  eventType: string,
  tool: string | null,
  summary: string,
): string {
  switch (eventType) {
    case "task_started":
      return "Task started";

    case "project_detected":
      return "Project detected";

    case "capability_selected":
      return summary.startsWith("answer:")
        ? "Direct conversational answer"
        : summary.startsWith("solve:")
          ? "General task solver"
          : summary.startsWith("modify:")
            ? "Code modification"
            : summary.startsWith("execute:")
              ? "Safe execution"
              : summary.startsWith("inspect:")
                ? "Repository inspection"
                : "Capability selected";

    case "action_proposed":
      return tool
        ? `Planning: ${tool}`
        : "Planning next action";

    case "tool_executed":
      return tool
        ? `Executed: ${tool}`
        : "Tool executed";

    case "validation_started":
      return "Validation started";

    case "validation_completed":
      return summary || "Validation completed";

    case "task_cancelling":
      return "Cancelling task";

    case "task_cancelled":
      return "Task cancelled";

    case "task_completed":
      return "Task completed";

    case "task_failed":
      return "Task failed";

    case "task_blocked":
      return "Task blocked";

    case "action_blocked":
    case "duplicate_action_blocked":
    case "repetition_blocked":
      return "Action blocked";

    default:
      return summary || eventType;
  }
}

function toActivityStep(
  message: Record<string, any>,
): ActivityStep {
  const eventType = String(
    message.type ?? "activity",
  );

  const tool =
    typeof message.tool === "string"
      ? message.tool
      : null;

  const summary =
    typeof message.summary === "string"
      ? message.summary
      : "";

  const status =
    (message.status ?? "planning") as TaskStatus;

  const id = Number(
    message.step_id ?? Date.now(),
  );

  let detail = summary;
  if (eventType === "capability_selected" && summary.includes(":")) {
    detail = summary.slice(summary.indexOf(":") + 1).trim();
  }

  return {
    id,
    kind: inferStepKind(
      tool,
      eventType,
    ),
    tool,
    label: formatLabel(
      eventType,
      tool,
      summary,
    ),
    detail,
    status,
    timestamp: new Date(
      message.timestamp ?? Date.now(),
    ).toLocaleTimeString(),
  };
}

function extractFinalAnswer(
  result: unknown,
  fallback: string,
): string {
  if (
    result &&
    typeof result === "object"
  ) {
    const state =
      result as Record<string, any>;

    if (
      typeof state.final_answer === "string"
    ) {
      return state.final_answer;
    }

    if (
      typeof state.answer === "string"
    ) {
      return state.answer;
    }
  }

  return fallback;
}

function normalizeHistoryItem(
  item: Record<string, any>,
): HistoryItem {
  const result = item.result;

  const fallback =
    typeof item.error === "string"
      ? item.error
      : "";

  return {
    taskId: String(
      item.task_id ?? "",
    ),

    task: String(
      item.task ?? "",
    ),

    status:
      (item.status ?? "failed") as TaskStatus,

    createdAt: String(
      item.created_at ?? "",
    ),

    completedAt:
      typeof item.completed_at === "string"
        ? item.completed_at
        : null,

    finalAnswer:
      extractFinalAnswer(
        result,
        fallback,
      ),

    error:
      typeof item.error === "string"
        ? item.error
        : null,

    conversationId:
      typeof item.conversation_id === "string"
        ? item.conversation_id
        : null,
  };
}

export const DEFAULT_API_URL = (
  import.meta.env.VITE_API_URL || "http://localhost:8000"
).replace(/\/+$/, "");

export const DEFAULT_WS_URL = DEFAULT_API_URL.replace(/^http/, "ws");

export class WebSocketLitaClient
  implements LitaClient
{
  private socket: WebSocket | null = null;

  private events:
    | LitaClientEvents
    | null = null;

  private currentTaskId:
    | string
    | null = null;

  constructor(
    private readonly httpBaseUrl: string = DEFAULT_API_URL,

    private readonly wsBaseUrl: string = DEFAULT_WS_URL,
  ) {}

  connect(
    events: LitaClientEvents,
  ): void {
    this.events = events;
  }

  startTask(
    task: string,
    conversationId?: string,
  ): void {
    void this.startTaskAsync(task, conversationId);
  }

  private async startTaskAsync(
    task: string,
    conversationId?: string,
  ): Promise<void> {
    this.disconnect();

    const body: Record<string, string> = {
      task,
    };
    if (conversationId) {
      body.conversation_id = conversationId;
    }

    const response = await fetch(
      `${this.httpBaseUrl}/tasks`,
      {
        method: "POST",
        headers: {
          "Content-Type":
            "application/json",
        },
        body: JSON.stringify(body),
      },
    );

    if (!response.ok) {
      let detail =
        `Failed to start task (${response.status}).`;

      try {
        const payload =
          await response.json();

        if (
          typeof payload.detail === "string"
        ) {
          detail =
            payload.detail;
        }
      } catch {
        // Keep the HTTP status fallback.
      }

      this.events?.onStatus(
        "failed",
      );

      this.events?.onDone(
        "failed",
        detail,
      );

      return;
    }

    const payload =
      (await response.json()) as {
        task_id: string;
      };

    this.currentTaskId =
      payload.task_id;

    const socket =
      new WebSocket(
        `${this.wsBaseUrl}/ws/task/${payload.task_id}`,
      );

    this.socket = socket;

    socket.onopen = () => {
      // The backend starts the task after the
      // task-scoped WebSocket is accepted.
    };

    socket.onmessage = (
      raw,
    ) => {
      try {
        const message =
          JSON.parse(
            raw.data,
          ) as Record<string, any>;

        const type =
          String(
            message.type ?? "",
          );

        if (
          type === "task_started" ||
          type === "project_detected"
        ) {
          this.events?.onStatus(
            (message.status ??
              "planning") as TaskStatus,
          );
        } else if (
          type === "approval_required"
        ) {
          this.events?.onStatus(
            "blocked",
          );
        } else if (
          type === "action_proposed"
        ) {
          this.events?.onStatus(
            "planning",
          );
        } else if (
          type === "validation_started"
        ) {
          this.events?.onStatus(
            "validating",
          );
        } else if (
          type === "task_cancelling"
        ) {
          this.events?.onStatus(
            "cancelling",
          );
        } else if (
          type === "task_cancelled"
        ) {
          this.events?.onStatus(
            "cancelled",
          );
        } else if (
          type === "task_completed"
        ) {
          this.events?.onStatus(
            "completed",
          );
        } else if (
          type === "task_failed"
        ) {
          this.events?.onStatus(
            "failed",
          );
        } else if (
          type === "task_blocked"
        ) {
          this.events?.onStatus(
            "blocked",
          );
        } else if (
          type === "action_blocked" ||
          type.includes("blocked")
        ) {
          this.events?.onStatus(
            "blocked",
          );
        } else if (
          message.status
        ) {
          this.events?.onStatus(
            message.status as TaskStatus,
          );
        }

        if (
          type === "approval_required" &&
          message.request &&
          typeof message.request ===
            "object"
        ) {
          this.events?.onApprovalRequest(
            message.request as ApprovalRequest,
          );

          return;
        }

        this.events?.onStep(
          toActivityStep(
            message,
          ),
        );

        if (
          type ===
            "task_completed" ||
          type ===
            "task_failed" ||
          type ===
            "task_blocked" ||
          type ===
            "task_cancelled"
        ) {
          const finalAnswer =
            typeof message.answer === "string" && message.answer.trim()
              ? message.answer.trim()
              : typeof message.summary === "string" && message.summary.trim()
                ? message.summary.trim()
                : typeof message.final_answer === "string" && message.final_answer.trim()
                  ? message.final_answer.trim()
                  : "";

          const finalStatus =
            (message.status ??
              (type ===
              "task_completed"
                ? "completed"
                : type ===
                  "task_cancelled"
                  ? "cancelled"
                  : type ===
                    "task_blocked"
                    ? "blocked"
                    : "failed")) as TaskStatus;

          this.events?.onDone(
            finalStatus,
            finalAnswer,
          );
        }
      } catch (error) {
        console.error(
          "Invalid event from Lita backend:",
          error,
        );
      }
    };

    socket.onerror = () => {
      this.events?.onStatus(
        "failed",
      );
    };

    socket.onclose = () => {
      this.socket = null;
    };
  }

  cancelTask(): void {
    void this.cancelTaskAsync();
  }

  private async cancelTaskAsync(): Promise<void> {
    const taskId =
      this.currentTaskId;

    if (!taskId) {
      console.error(
        "Cannot cancel task: no active task.",
      );
      return;
    }

    this.events?.onStatus(
      "cancelling",
    );

    try {
      const response =
        await fetch(
          `${this.httpBaseUrl}/tasks/${taskId}/cancel`,
          {
            method: "POST",
          },
        );

      if (!response.ok) {
        let detail =
          `Failed to cancel task (${response.status}).`;

        try {
          const payload =
            await response.json();

          if (
            typeof payload.detail ===
            "string"
          ) {
            detail =
              payload.detail;
          }
        } catch {
          // Keep the HTTP status fallback.
        }

        console.error(detail);
      }
    } catch (error) {
      console.error(
        "Failed to send task cancellation request:",
        error,
      );
    }
  }

  async getHistory(): Promise<
    HistoryItem[]
  > {
    const response =
      await fetch(
        `${this.httpBaseUrl}/history`,
      );

    if (!response.ok) {
      throw new Error(
        `Failed to load history (${response.status}).`,
      );
    }

    const payload =
      await response.json();

    if (!Array.isArray(payload)) {
      return [];
    }

    return payload
      .filter(
        (item) =>
          item &&
          typeof item === "object",
      )
      .map(
        (item) =>
          normalizeHistoryItem(
            item as Record<
              string,
              any
            >,
          ),
      );
  }

  respondToApproval(
    id: string,
    approved: boolean,
  ): void {
    if (
      !this.socket ||
      this.socket.readyState !==
        WebSocket.OPEN
    ) {
      console.error(
        "Cannot respond to approval: task WebSocket is not connected.",
      );

      return;
    }

    this.socket.send(
      JSON.stringify({
        type:
          "approval_response",

        approval_id: id,

        approved,
      }),
    );
  }

  async getProject(): Promise<ProjectInfo> {
    const response =
      await fetch(
        `${this.httpBaseUrl}/project`,
      );

    if (!response.ok) {
      throw new Error(
        `Failed to load project (${response.status}).`,
      );
    }

    const payload =
      await response.json();

    return {
      root: String(
        payload.root ?? "",
      ),

      languages:
        Array.isArray(
          payload.languages,
        )
          ? payload.languages
          : [],

      testFrameworks:
        Array.isArray(
          payload.test_frameworks,
        )
          ? payload.test_frameworks
          : [],

      changedFiles:
        Array.isArray(
          payload.changedFiles,
        )
          ? payload.changedFiles
          : [],
    };
  }

  async getConversations(): Promise<ConversationSummary[]> {
    const response = await fetch(`${this.httpBaseUrl}/conversations`);
    if (!response.ok) {
      throw new Error(`Failed to load conversations (${response.status}).`);
    }
    const data = await response.json();
    return data.map((item: any) => ({
      conversationId: String(item.conversation_id),
      title: String(item.title || "New Conversation"),
      createdAt: String(item.created_at),
      updatedAt: String(item.updated_at),
      messageCount: Number(item.message_count || 0),
    }));
  }

  async getConversation(conversationId: string): Promise<ConversationDetail> {
    const response = await fetch(
      `${this.httpBaseUrl}/conversations/${encodeURIComponent(conversationId)}`
    );
    if (!response.ok) {
      throw new Error(`Failed to load conversation (${response.status}).`);
    }
    const data = await response.json();
    return {
      conversationId: String(data.conversation_id),
      title: String(data.title || "New Conversation"),
      createdAt: String(data.created_at),
      updatedAt: String(data.updated_at),
      messages: Array.isArray(data.messages) ? data.messages : [],
    };
  }

  async renameConversation(conversationId: string, title: string): Promise<void> {
    const response = await fetch(
      `${this.httpBaseUrl}/conversations/${encodeURIComponent(conversationId)}`,
      {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title }),
      }
    );
    if (!response.ok) {
      throw new Error(`Failed to rename conversation (${response.status}).`);
    }
  }

  async deleteConversation(conversationId: string): Promise<void> {
    const response = await fetch(
      `${this.httpBaseUrl}/conversations/${encodeURIComponent(conversationId)}`,
      {
        method: "DELETE",
      }
    );
    if (!response.ok) {
      throw new Error(`Failed to delete conversation (${response.status}).`);
    }
  }

  disconnect(): void {
    this.socket?.close();

    this.socket = null;

    this.currentTaskId =
      null;
  }
}