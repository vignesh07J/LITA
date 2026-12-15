from __future__ import annotations

import sys
import threading

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from agent.runtime_v3 import CodingAgentRuntimeV3


class AgentWorker(QObject):
    finished = Signal(str)
    failed = Signal(str)

    def __init__(self, task: str) -> None:
        super().__init__()
        self.task = task

    @Slot()
    def run(self) -> None:
        try:
            runtime = CodingAgentRuntimeV3()

            # The current V3 tools use console approval prompts.
            # Keep the agent execution isolated in this worker thread.
            report = runtime.run(self.task)

            self.finished.emit(
                f"Status: {report.status.value}\n\n"
                f"{report.answer}"
            )

        except Exception as error:
            self.failed.emit(
                f"{type(error).__name__}: {error}"
            )


class LitaWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()

        self.thread: QThread | None = None
        self.worker: AgentWorker | None = None

        self.setWindowTitle("Lita")
        self.resize(1000, 700)

        root = QWidget()
        self.setCentralWidget(root)

        layout = QVBoxLayout(root)

        title = QLabel("LITA")
        title.setStyleSheet(
            "font-size: 28px; font-weight: 700;"
        )

        subtitle = QLabel(
            "Local AI coding assistant"
        )
        subtitle.setStyleSheet(
            "font-size: 14px; color: #777;"
        )

        layout.addWidget(title)
        layout.addWidget(subtitle)

        layout.addSpacing(12)

        self.task_input = QLineEdit()
        self.task_input.setPlaceholderText(
            "Tell Lita what you want it to do..."
        )
        self.task_input.setMinimumHeight(44)

        layout.addWidget(self.task_input)

        button_row = QHBoxLayout()

        self.run_button = QPushButton("Run Task")
        self.run_button.setMinimumHeight(42)
        self.run_button.clicked.connect(
            self.start_task
        )

        self.clear_button = QPushButton("Clear")
        self.clear_button.setMinimumHeight(42)
        self.clear_button.clicked.connect(
            self.clear_output
        )

        button_row.addWidget(self.run_button)
        button_row.addWidget(self.clear_button)

        layout.addLayout(button_row)

        layout.addSpacing(12)

        self.output = QTextEdit()
        self.output.setReadOnly(True)
        self.output.setPlaceholderText(
            "Lita's task results will appear here..."
        )

        layout.addWidget(self.output)

        self.status_label = QLabel("Ready")
        self.status_label.setStyleSheet(
            "font-size: 13px; color: #666;"
        )

        layout.addWidget(self.status_label)

    def start_task(self) -> None:
        task = self.task_input.text().strip()

        if not task:
            QMessageBox.warning(
                self,
                "Missing task",
                "Enter a task for Lita first.",
            )
            return

        if self.thread is not None:
            QMessageBox.information(
                self,
                "Task running",
                "Lita is already working on a task.",
            )
            return

        self.output.append(
            f"> {task}\n"
        )
        self.output.append(
            "Lita is working...\n"
        )

        self.status_label.setText(
            "Running..."
        )
        self.run_button.setEnabled(False)

        self.thread = QThread()
        self.worker = AgentWorker(task)

        self.worker.moveToThread(self.thread)

        self.thread.started.connect(
            self.worker.run
        )

        self.worker.finished.connect(
            self.task_finished
        )

        self.worker.failed.connect(
            self.task_failed
        )

        self.worker.finished.connect(
            self.thread.quit
        )

        self.worker.failed.connect(
            self.thread.quit
        )

        self.thread.finished.connect(
            self.cleanup_thread
        )

        self.thread.start()

    @Slot(str)
    def task_finished(self, message: str) -> None:
        self.output.append(
            "\n" + message + "\n"
        )
        self.status_label.setText(
            "Completed"
        )
        self.run_button.setEnabled(True)

    @Slot(str)
    def task_failed(self, message: str) -> None:
        self.output.append(
            "\nERROR:\n" + message + "\n"
        )
        self.status_label.setText(
            "Failed"
        )
        self.run_button.setEnabled(True)

    def cleanup_thread(self) -> None:
        if self.worker is not None:
            self.worker.deleteLater()

        if self.thread is not None:
            self.thread.deleteLater()

        self.worker = None
        self.thread = None

    def clear_output(self) -> None:
        self.output.clear()
        self.status_label.setText(
            "Ready"
        )


def main() -> None:
    app = QApplication(sys.argv)

    window = LitaWindow()
    window.show()

    sys.exit(
        app.exec()
    )


if __name__ == "__main__":
    main()