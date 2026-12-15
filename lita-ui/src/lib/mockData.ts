import { ActivityStep, ProjectInfo, RequirementView } from "../types";

export const mockProject: ProjectInfo = {
  root: "./workspace",
  languages: ["python"],
  testFrameworks: ["unittest"],
  changedFiles: ["hello.py", "test_hello.py"],
};

export const mockRequirements: RequirementView[] = [
  { description: "hello.py exists", satisfied: true },
  { description: "test_hello.py exists", satisfied: true },
  { description: "tests pass", satisfied: false },
  { description: "validation passes", satisfied: false },
];

export const mockSteps: ActivityStep[] = [
  {
    id: 1,
    kind: "list",
    tool: "list_files",
    label: "Inspected workspace",
    detail: "hello.py, test_hello.py, README.md",
    status: "progress",
    timestamp: "10:14:02",
  },
  {
    id: 2,
    kind: "read",
    tool: "read_file",
    label: "Read hello.py",
    detail: 'def greet(name):\n    print(f"Hello, {name}!")',
    status: "progress",
    timestamp: "10:14:05",
  },
  {
    id: 3,
    kind: "edit",
    tool: "edit_file",
    label: "Edited hello.py",
    detail: "greet(name) now returns the greeting instead of printing it.",
    status: "progress",
    timestamp: "10:14:19",
  },
  {
    id: 4,
    kind: "edit",
    tool: "edit_file",
    label: "Edited test_hello.py",
    detail: "Added a unittest.TestCase covering greet(\"Alice\").",
    status: "progress",
    timestamp: "10:14:31",
  },
  {
    id: 5,
    kind: "validate",
    tool: "run_terminal",
    label: "Validation: python compile check",
    detail: "hello.py compiled successfully.",
    status: "validated",
    timestamp: "10:14:33",
  },
  {
    id: 6,
    kind: "test",
    tool: "run_terminal",
    label: "Requested test: test_hello",
    detail: "python -m unittest -v test_hello\nRan 1 test in 0.001s\nOK",
    status: "validated",
    timestamp: "10:14:34",
  },
];
