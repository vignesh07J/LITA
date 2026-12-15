"""Isolated command-line test entry point for Runtime V3."""
from agent.runtime_v3 import CodingAgentRuntimeV3

def main() -> None:
    runtime = CodingAgentRuntimeV3()
    print("Lita Agent Engine V3. Type exit to quit.")
    while True:
        task = input("\nTask: ").strip()
        if task.lower() in {"exit", "quit"}: return
        if not task: continue
        report = runtime.run(task)
        print(f"\nStatus: {report.status.value}")
        print(f"Steps: {len(report.state.steps)}")
        for step in report.state.steps:
            print(f"  {step.id}. {step.status.value}: {step.action.tool or step.action.kind.value} - {step.result.summary[:240]}")
        print("\nFinal answer:\n" + report.answer)

if __name__ == "__main__": main()
