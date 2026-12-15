import { ProjectInfo, RequirementView } from "../types";

interface ProjectPanelProps {
  project: ProjectInfo | null;
  requirements: RequirementView[];
}

function Section({
  title,
  count,
  children,
}: {
  title: string;
  count?: number;
  children: React.ReactNode;
}) {
  return (
    <section className="border-b border-hairline px-5 py-5 last:border-b-0">
      <div className="mb-3 flex items-center justify-between gap-3">
        <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-inkfaint">
          {title}
        </div>

        {typeof count === "number" && (
          <span className="rounded-full border border-hairline bg-panelraised px-2 py-0.5 font-mono text-[9px] text-inkfaint">
            {count}
          </span>
        )}
      </div>

      {children}
    </section>
  );
}

function StatusDot({ active }: { active: boolean }) {
  return (
    <span
      className={[
        "mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full",
        active ? "bg-success" : "bg-hairline",
      ].join(" ")}
    />
  );
}

function EmptyState({ children }: { children: React.ReactNode }) {
  return (
    <div className="rounded-md border border-dashed border-hairline bg-panelraised/40 px-3 py-3 text-[11px] leading-5 text-inkfaint">
      {children}
    </div>
  );
}

export default function ProjectPanel({
  project,
  requirements,
}: ProjectPanelProps) {
  const changedFiles = project?.changedFiles ?? [];
  const languages = project?.languages ?? [];
  const testFrameworks = project?.testFrameworks ?? [];

  const satisfiedCount = requirements.filter(
    (item) => item.satisfied,
  ).length;

  return (
    <aside className="hidden h-full w-80 shrink-0 flex-col overflow-y-auto border-l border-hairline bg-panel/95 xl:flex">
      {/* Workspace */}
      <Section title="Workspace">
        {project ? (
          <div className="space-y-3">
            <div className="flex items-center gap-2">
              <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-hairline bg-panelraised text-inkfaint">
                <svg
                  width="15"
                  height="15"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.8"
                >
                  <path
                    d="M3 7.5A2.5 2.5 0 0 1 5.5 5H9l2 2h7.5A2.5 2.5 0 0 1 21 9.5v7A2.5 2.5 0 0 1 18.5 19h-13A2.5 2.5 0 0 1 3 16.5v-9Z"
                    strokeLinejoin="round"
                  />
                </svg>
              </div>

              <div className="min-w-0">
                <div className="text-[11px] font-medium text-ink">
                  Active workspace
                </div>
                <div className="mt-0.5 text-[10px] text-inkfaint">
                  Lita is operating here
                </div>
              </div>
            </div>

            <div
              className="truncate rounded-md border border-hairline bg-void px-3 py-2.5 font-mono text-[10px] text-inksoft"
              title={project.root}
            >
              {project.root}
            </div>

            {(languages.length > 0 ||
              testFrameworks.length > 0) && (
              <div className="space-y-2">
                {languages.length > 0 && (
                  <div>
                    <div className="mb-1.5 text-[9px] uppercase tracking-[0.12em] text-inkfaint">
                      Languages
                    </div>

                    <div className="flex flex-wrap gap-1.5">
                      {languages.map((item) => (
                        <span
                          key={`language-${item}`}
                          className="rounded-full border border-hairline bg-panelraised px-2 py-1 font-mono text-[10px] text-inksoft"
                        >
                          {item}
                        </span>
                      ))}
                    </div>
                  </div>
                )}

                {testFrameworks.length > 0 && (
                  <div>
                    <div className="mb-1.5 text-[9px] uppercase tracking-[0.12em] text-inkfaint">
                      Test framework
                    </div>

                    <div className="flex flex-wrap gap-1.5">
                      {testFrameworks.map((item) => (
                        <span
                          key={`framework-${item}`}
                          className="rounded-full border border-verify/30 bg-verifysoft px-2 py-1 font-mono text-[10px] text-verify"
                        >
                          {item}
                        </span>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        ) : (
          <div className="flex items-center gap-3">
            <div className="h-8 w-8 animate-pulse rounded-lg bg-panelraised" />
            <div className="space-y-1.5">
              <div className="h-2.5 w-24 animate-pulse rounded bg-panelraised" />
              <div className="h-2 w-36 animate-pulse rounded bg-panelraised" />
            </div>
          </div>
        )}
      </Section>

      {/* Changed files */}
      <Section
        title="Changed files"
        count={changedFiles.length}
      >
        {changedFiles.length > 0 ? (
          <div className="space-y-2">
            {changedFiles.map((file) => (
              <div
                key={file}
                className="group flex items-center gap-2.5 rounded-md border border-hairline bg-panelraised px-2.5 py-2 transition hover:border-verify/20 hover:bg-panel"
              >
                <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded border border-verify/20 bg-verifysoft text-verify">
                  <svg
                    width="11"
                    height="11"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                  >
                    <path
                      d="M12 5v14M5 12h14"
                      strokeLinecap="round"
                    />
                  </svg>
                </span>

                <span
                  className="min-w-0 truncate font-mono text-[10px] text-inksoft"
                  title={file}
                >
                  {file}
                </span>
              </div>
            ))}
          </div>
        ) : (
          <EmptyState>
            Files changed by the active task will appear here.
          </EmptyState>
        )}
      </Section>

      {/* Task checks */}
      <Section
        title="Task checks"
        count={requirements.length}
      >
        {requirements.length > 0 ? (
          <div className="space-y-2">
            <div className="mb-3 flex items-center justify-between rounded-md border border-hairline bg-panelraised px-3 py-2">
              <span className="text-[10px] text-inkfaint">
                Requirements
              </span>

              <span
                className={[
                  "font-mono text-[10px] font-medium",
                  satisfiedCount === requirements.length
                    ? "text-success"
                    : "text-inksoft",
                ].join(" ")}
              >
                {satisfiedCount}/{requirements.length}
              </span>
            </div>

            {requirements.map((item) => (
              <div
                key={item.description}
                className={[
                  "flex gap-2.5 rounded-md border px-3 py-2",
                  item.satisfied
                    ? "border-success/15 bg-successsoft/30"
                    : "border-hairline bg-panelraised",
                ].join(" ")}
              >
                <StatusDot active={item.satisfied} />

                <div className="min-w-0 flex-1">
                  <div
                    className={[
                      "text-[10px] leading-5",
                      item.satisfied
                        ? "text-inksoft"
                        : "text-ink",
                    ].join(" ")}
                  >
                    {item.description}
                  </div>

                  <div className="mt-0.5 text-[9px] uppercase tracking-[0.1em] text-inkfaint">
                    {item.satisfied
                      ? "Verified"
                      : "Pending"}
                  </div>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <EmptyState>
            Requirements and verification evidence will appear
            here while Lita works.
          </EmptyState>
        )}
      </Section>
    </aside>
  );
}