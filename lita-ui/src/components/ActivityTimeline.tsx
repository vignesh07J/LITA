import { ActivityStep, StepKind } from "../types";

const iconProps = {
  width: 14,
  height: 14,
  viewBox: "0 0 24 24",
  fill: "none",
  strokeWidth: 2,
  stroke: "currentColor",
};

const kindStyle: Record<
  StepKind,
  {
    icon: JSX.Element;
    ring: string;
    tint: string;
  }
> = {
  planning: {
    icon: (
      <svg {...iconProps}>
        <path d="M12 3a9 9 0 1 0 9 9" strokeLinecap="round" />
        <path d="M12 3v9l6 3" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    ),
    ring: "border-crimson/40",
    tint: "bg-crimsonsoft text-crimson",
  },

  read: {
    icon: (
      <svg {...iconProps}>
        <path
          d="M4 5.5A2.5 2.5 0 0 1 6.5 3H19v16.5a1.5 1.5 0 0 1-1.5 1.5H6.5A2.5 2.5 0 0 1 4 18.5v-13Z"
          strokeLinejoin="round"
        />
        <path d="M8 8h8M8 12h8" strokeLinecap="round" />
      </svg>
    ),
    ring: "border-hairline",
    tint: "bg-panelraised text-inksoft",
  },

  list: {
    icon: (
      <svg {...iconProps}>
        <path
          d="M4 6h16M4 12h16M4 18h10"
          strokeLinecap="round"
        />
      </svg>
    ),
    ring: "border-hairline",
    tint: "bg-panelraised text-inksoft",
  },

  edit: {
    icon: (
      <svg {...iconProps}>
        <path d="M12 20h9" strokeLinecap="round" />
        <path
          d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"
          strokeLinejoin="round"
        />
      </svg>
    ),
    ring: "border-crimson/40",
    tint: "bg-crimsonsoft text-crimson",
  },

  create: {
    icon: (
      <svg {...iconProps}>
        <path d="M12 5v14M5 12h14" strokeLinecap="round" />
      </svg>
    ),
    ring: "border-crimson/40",
    tint: "bg-crimsonsoft text-crimson",
  },

  validate: {
    icon: (
      <svg {...iconProps}>
        <path
          d="M9 12l2 2 4-4"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <circle cx="12" cy="12" r="9" />
      </svg>
    ),
    ring: "border-success/40",
    tint: "bg-successsoft text-success",
  },

  test: {
    icon: (
      <svg {...iconProps}>
        <path
          d="M9 3h6M10 3v5.5L5.5 17a2 2 0 0 0 1.8 3h9.4a2 2 0 0 0 1.8-3L14 8.5V3"
          strokeLinejoin="round"
        />
      </svg>
    ),
    ring: "border-success/40",
    tint: "bg-successsoft text-success",
  },

  complete: {
    icon: (
      <svg {...iconProps}>
        <path
          d="M5 13l4 4L19 7"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    ),
    ring: "border-success/40",
    tint: "bg-successsoft text-success",
  },

  failed: {
    icon: (
      <svg {...iconProps}>
        <path
          d="M6 6l12 12M18 6L6 18"
          strokeLinecap="round"
        />
      </svg>
    ),
    ring: "border-danger/40",
    tint: "bg-dangersoft text-danger",
  },

  blocked: {
    icon: (
      <svg {...iconProps}>
        <circle cx="12" cy="12" r="9" />
        <path d="M8 8l8 8" strokeLinecap="round" />
      </svg>
    ),
    ring: "border-crimson/40",
    tint: "bg-crimsonsoft text-crimson",
  },
};

function friendlyStepLabel(label: string): string {
  if (label.startsWith("answer:") || label.toLowerCase().includes("informational request")) {
    return "Direct answer";
  }
  if (label === "Planning next action") {
    return "Determining next step";
  }
  if (label === "Project detected") {
    return "Workspace inspected";
  }
  if (label === "Validation started") {
    return "Verifying changes";
  }
  if (label === "Validation completed") {
    return "Verification completed";
  }
  return label;
}

function detailPreview(detail: string): string {
  const normalized = detail.trim().replace(/\s+/g, " ");

  if (normalized.length <= 160) {
    return normalized;
  }

  return `${normalized.slice(0, 160)}…`;
}

function isLongDetail(detail: string): boolean {
  return detail.trim().length > 180;
}

function StepRow({
  step,
  index,
}: {
  step: ActivityStep;
  index: number;
}) {
  const style = kindStyle[step.kind] ?? kindStyle.planning;
  const rawDetail = step.detail?.trim() ?? "";
  const hasDetail = rawDetail.length > 0;
  const longDetail = isLongDetail(rawDetail);

  const isSuccessKind =
    step.kind === "validate" ||
    step.kind === "test" ||
    step.kind === "complete";

  const isFailureKind =
    step.kind === "failed" ||
    step.kind === "blocked";

  const displayLabel = friendlyStepLabel(step.label);

  return (
    <div className="relative flex gap-3 px-4 py-2.5 hover:bg-panelraised/30 transition-colors rounded-lg">
      <div className="flex flex-col items-center">
        <div
          className={[
            "relative z-10 flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-full border",
            style.ring,
            style.tint,
          ].join(" ")}
        >
          {style.icon}
        </div>

        {index > -1 && (
          <div className="mt-1 w-px flex-1 bg-hairline/60" />
        )}
      </div>

      <div className="min-w-0 flex-1 pb-1">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span
                className={[
                  "text-[12px] font-medium",
                  isFailureKind
                    ? "text-danger"
                    : isSuccessKind
                      ? "text-ink"
                      : "text-ink",
                ].join(" ")}
              >
                {displayLabel}
              </span>

              {step.kind === "planning" && (
                <span className="rounded-full border border-crimson/25 bg-crimsonsoft px-2 py-0.5 text-[9px] font-medium text-crimson">
                  plan
                </span>
              )}

              {step.kind === "validate" && (
                <span className="rounded-full border border-success/25 bg-successsoft px-2 py-0.5 text-[9px] font-medium text-success">
                  verified
                </span>
              )}

              {step.kind === "test" && (
                <span className="rounded-full border border-success/25 bg-successsoft px-2 py-0.5 text-[9px] font-medium text-success">
                  check
                </span>
              )}
            </div>
          </div>

          <span className="flex-shrink-0 font-mono text-[10px] text-inkfaint">
            {step.timestamp}
          </span>
        </div>

        {!hasDetail ? (
          <div className="mt-0.5 text-[11px] text-inkfaint">
            Completed.
          </div>
        ) : longDetail ? (
          <details className="group mt-1.5">
            <summary className="flex cursor-pointer list-none items-center justify-between gap-3 rounded-lg border border-hairline bg-panelraised/60 px-3 py-1.5 marker:content-none transition hover:border-hairline hover:bg-panelraised">
              <span className="min-w-0 flex-1 truncate font-mono text-[11px] leading-5 text-inksoft">
                {detailPreview(rawDetail)}
              </span>

              <span className="flex-shrink-0 text-[10px] font-medium text-crimson hover:text-crimsonhover">
                <span className="group-open:hidden">View details</span>
                <span className="hidden group-open:inline">Hide details</span>
              </span>
            </summary>

            <div className="mt-2 overflow-hidden rounded-lg border border-hairline bg-void">
              <div className="flex items-center justify-between border-b border-hairline bg-panelraised/50 px-3 py-1.5">
                <span className="text-[10px] font-medium uppercase tracking-[0.1em] text-inkfaint">
                  Output & Evidence
                </span>

                <span className="font-mono text-[10px] text-inkfaint">
                  {rawDetail.length} chars
                </span>
              </div>

              <pre
                className={[
                  "max-h-72 overflow-auto whitespace-pre-wrap px-3 py-2.5 font-mono text-[11px] leading-5",
                  isFailureKind ? "text-danger" : "text-inksoft",
                ].join(" ")}
              >
                {rawDetail}
              </pre>
            </div>
          </details>
        ) : (
          <div
            className={[
              "mt-1.5 rounded-lg border px-3 py-1.5 font-mono text-[11px] leading-5",
              isFailureKind
                ? "border-danger/25 bg-dangersoft text-danger"
                : isSuccessKind
                  ? "border-success/20 bg-successsoft/20 text-inksoft"
                  : "border-hairline bg-panelraised/50 text-inksoft",
            ].join(" ")}
          >
            {rawDetail}
          </div>
        )}
      </div>
    </div>
  );
}

export default function ActivityTimeline({
  steps,
}: {
  steps: ActivityStep[];
}) {
  if (steps.length === 0) {
    return (
      <div className="flex flex-1 items-center justify-center px-4 py-8 text-center">
        <div className="max-w-xs text-inkfaint text-[12px]">
          No activity steps recorded yet.
        </div>
      </div>
    );
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      <div className="flex items-center justify-between border-b border-hairline bg-panel/90 px-4 py-2">
        <div className="text-[11px] font-semibold uppercase tracking-wider text-inksoft">
          Execution Activity ({steps.length})
        </div>
        <div className="text-[10px] text-inkfaint">Evidence Log</div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto py-1.5 px-1">
        {steps.map((step, index) => (
          <StepRow
            key={step.id || index}
            step={step}
            index={index}
          />
        ))}
      </div>
    </div>
  );
}