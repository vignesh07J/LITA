import { ApprovalRequest } from "../types";

interface ApprovalDialogProps {
  request: ApprovalRequest;
  onRespond: (approved: boolean) => void;
}

function DiffView({ diff }: { diff: string }) {
  const lines = diff.split("\n");

  let addedCount = 0;
  let removedCount = 0;

  for (const line of lines) {
    if (line.startsWith("+") && !line.startsWith("+++")) {
      addedCount += 1;
    }

    if (line.startsWith("-") && !line.startsWith("---")) {
      removedCount += 1;
    }
  }

  return (
    <div className="overflow-hidden rounded-lg border border-hairline bg-void">
      <div className="flex items-center justify-between border-b border-hairline bg-panelraised px-3 py-2">
        <div className="flex items-center gap-2">
          <span className="text-[10px] font-semibold uppercase tracking-[0.12em] text-inkfaint">
            Proposed change
          </span>

          {addedCount > 0 && (
            <span className="rounded-full border border-success/20 bg-successsoft px-2 py-0.5 font-mono text-[9px] font-medium text-success">
              +{addedCount}
            </span>
          )}

          {removedCount > 0 && (
            <span className="rounded-full border border-danger/20 bg-dangersoft px-2 py-0.5 font-mono text-[9px] font-medium text-danger">
              -{removedCount}
            </span>
          )}
        </div>

        <span className="font-mono text-[9px] text-inkfaint">
          unified diff
        </span>
      </div>

      <pre className="max-h-96 overflow-auto font-mono text-[11px] leading-5">
        {lines.map((line, index) => {
          const added =
            line.startsWith("+") && !line.startsWith("+++");

          const removed =
            line.startsWith("-") && !line.startsWith("---");

          const header =
            line.startsWith("@@") ||
            line.startsWith("diff ") ||
            line.startsWith("---") ||
            line.startsWith("+++");

          let className =
            "block min-w-full px-3 whitespace-pre";

          if (added) {
            className += " bg-successsoft text-success";
          } else if (removed) {
            className += " bg-dangersoft text-danger";
          } else if (header) {
            className += " bg-panelraised text-info";
          } else {
            className += " text-inksoft";
          }

          return (
            <div key={`${index}-${line}`} className={className}>
              {line || " "}
            </div>
          );
        })}
      </pre>
    </div>
  );
}

function FileIcon() {
  return (
    <svg
      width="15"
      height="15"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
    >
      <path
        d="M6 3h8l4 4v14H6V3Z"
        strokeLinejoin="round"
      />
      <path
        d="M14 3v5h4"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function CommandIcon() {
  return (
    <svg
      width="15"
      height="15"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
    >
      <path
        d="m7 8 4 4-4 4M13 16h4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export default function ApprovalDialog({
  request,
  onRespond,
}: ApprovalDialogProps) {
  const isFileChange = request.kind === "file_change";

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-void/75 px-4 py-6 backdrop-blur-sm">
      <div className="flex max-h-[90vh] w-full max-w-3xl flex-col overflow-hidden rounded-xl border border-hairline bg-panel shadow-2xl">
        {/* Header */}
        <div className="border-b border-hairline px-5 py-4">
          <div className="flex items-start justify-between gap-4">
            <div className="flex min-w-0 items-start gap-3">
              <div
                className={[
                  "flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border",
                  isFileChange
                    ? "border-verify/20 bg-verifysoft text-verify"
                    : "border-info/20 bg-infosoft text-info",
                ].join(" ")}
              >
                {isFileChange ? (
                  <FileIcon />
                ) : (
                  <CommandIcon />
                )}
              </div>

              <div className="min-w-0">
                <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-inkfaint">
                  Approval required
                </div>

                <div className="mt-1 text-[14px] font-semibold text-ink">
                  {isFileChange
                    ? "Review file change"
                    : "Review terminal command"}
                </div>

                <div
                  className="mt-1 truncate font-mono text-[11px] text-inksoft"
                  title={request.title}
                >
                  {request.title}
                </div>
              </div>
            </div>

            <span
              className={[
                "shrink-0 rounded-full border px-2.5 py-1 text-[9px] font-medium uppercase tracking-[0.12em]",
                isFileChange
                  ? "border-verify/20 bg-verifysoft text-verify"
                  : "border-info/20 bg-infosoft text-info",
              ].join(" ")}
            >
              {isFileChange ? "File change" : "Command"}
            </span>
          </div>
        </div>

        {/* Content */}
        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          {isFileChange ? (
            request.diff ? (
              <DiffView diff={request.diff} />
            ) : (
              <div className="rounded-lg border border-dashed border-hairline bg-panelraised px-4 py-4 text-[11px] text-inkfaint">
                No textual changes were detected.
              </div>
            )
          ) : request.command ? (
            <div className="overflow-hidden rounded-lg border border-hairline bg-void">
              <div className="border-b border-hairline bg-panelraised px-3 py-2">
                <span className="text-[10px] font-semibold uppercase tracking-[0.12em] text-inkfaint">
                  Command
                </span>
              </div>

              <pre className="overflow-x-auto whitespace-pre-wrap px-4 py-4 font-mono text-[12px] leading-5 text-ink">
                {request.command}
              </pre>
            </div>
          ) : (
            <div className="rounded-lg border border-dashed border-hairline bg-panelraised px-4 py-4 text-[11px] text-inkfaint">
              No command details were provided.
            </div>
          )}

          <div className="mt-3 rounded-md border border-hairline bg-panelraised/50 px-3 py-2 text-[10px] leading-5 text-inkfaint">
            Lita is waiting for your approval before applying this
            change.
          </div>
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between gap-3 border-t border-hairline bg-panel px-5 py-3">
          <div className="text-[10px] text-inkfaint">
            Review carefully before approving.
          </div>

          <div className="flex shrink-0 items-center gap-2">
            <button
              type="button"
              onClick={() => onRespond(false)}
              className="rounded-md border border-hairline bg-panelraised px-4 py-2 text-[12px] font-medium text-inksoft transition hover:border-danger/20 hover:bg-dangersoft hover:text-danger"
            >
              Reject
            </button>

            <button
              type="button"
              onClick={() => onRespond(true)}
              className="rounded-xl bg-crimson px-5 py-2 text-[12px] font-semibold text-white shadow-sm shadow-crimson/30 transition hover:bg-crimsonhover active:scale-[0.98] focus:outline-none focus:ring-2 focus:ring-crimson/50"
            >
              Approve
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}