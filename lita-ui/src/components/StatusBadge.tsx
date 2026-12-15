import { TaskStatus } from "../types";

const statusMap: Record<
  TaskStatus,
  { label: string; dot: string; text: string }
> = {
  idle: {
    label: "Ready",
    dot: "bg-inkfaint",
    text: "text-inksoft",
  },

  planning: {
    label: "Thinking",
    dot: "bg-crimson animate-pulse",
    text: "text-crimson",
  },

  executing: {
    label: "Working",
    dot: "bg-crimson animate-pulse",
    text: "text-crimson",
  },

  progress: {
    label: "Working",
    dot: "bg-crimson animate-pulse",
    text: "text-crimson",
  },

  no_progress: {
    label: "Retrying",
    dot: "bg-crimson animate-pulse",
    text: "text-crimson",
  },

  repeated_action: {
    label: "Retrying",
    dot: "bg-crimson animate-pulse",
    text: "text-crimson",
  },

  validating: {
    label: "Validating",
    dot: "bg-crimson animate-pulse",
    text: "text-crimson",
  },

  validated: {
    label: "Verified",
    dot: "bg-success",
    text: "text-success",
  },

  blocked: {
    label: "Approval needed",
    dot: "bg-crimson animate-pulse",
    text: "text-crimson",
  },

  completed: {
    label: "Completed",
    dot: "bg-success",
    text: "text-success",
  },

  failed: {
    label: "Failed",
    dot: "bg-danger",
    text: "text-danger",
  },

  cancelling: {
    label: "Stopping",
    dot: "bg-danger animate-pulse",
    text: "text-danger",
  },

  cancelled: {
    label: "Cancelled",
    dot: "bg-inkfaint",
    text: "text-inksoft",
  },
};

export default function StatusBadge({
  status,
}: {
  status: TaskStatus;
}) {
  const s = statusMap[status] ?? statusMap.idle;

  return (
    <div className="flex items-center gap-2 rounded-full border border-hairline bg-panelraised px-2.5 py-1 select-none">
      <span className={`h-1.5 w-1.5 rounded-full ${s.dot}`} />
      <span className={`text-[11px] font-medium ${s.text}`}>
        {s.label}
      </span>
    </div>
  );
}