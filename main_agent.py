"""CLI entry point for the v2 coding-agent runtime; leaves the legacy UI intact."""

from agent.runtime_v2 import CodingAgentRuntime


def main() -> None:
    agent = CodingAgentRuntime()
    print("Lita Agent Engine v2. Type 'exit' to quit.")
    while True:
        task = input("\nTask: ").strip()
        if task.lower() in {"exit", "quit"}:
            return
        if not task:
            continue
        report = agent.run(task)
        print(f"\n{report.status.upper()}: {report.message}")
        if report.changed_paths:
            print("Changed: " + ", ".join(report.changed_paths))


if __name__ == "__main__":
    main()
