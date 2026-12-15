// Mirrors agent/task_state_v3.py's TaskStatus enum values.

export type TaskStatus =
  | "planning"
  | "executing"
  | "progress"
  | "no_progress"
  | "repeated_action"
  | "blocked"
  | "validating"
  | "validated"
  | "completed"
  | "failed"
  | "cancelling"
  | "cancelled"
  | "idle";

export type StepKind =
  | "planning"
  | "read"
  | "edit"
  | "create"
  | "list"
  | "validate"
  | "test"
  | "complete"
  | "failed"
  | "blocked";

export interface ActivityStep {
  id: number;
  kind: StepKind;
  tool: string | null;
  label: string;
  detail: string;
  status: TaskStatus;
  timestamp: string;
}

export interface RequirementView {
  description: string;
  satisfied: boolean;
}

export interface ApprovalRequest {
  id: string;
  kind: "file_change" | "command";
  title: string;
  path?: string;
  diff?: string;
  command?: string;
}

export interface ProjectInfo {
  root: string;
  languages: string[];
  testFrameworks: string[];
  changedFiles: string[];
}

export interface TaskSession {
  status: TaskStatus;
  task: string;
  steps: ActivityStep[];
  requirements: RequirementView[];
  finalAnswer: string | null;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  timestamp: string;
  status?: TaskStatus;
  capability?: string;
  steps?: ActivityStep[];
  error?: string | null;
}