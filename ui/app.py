import sys

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.brain import brain


class BrainWorker(QObject):
    finished = Signal(str)
    error = Signal(str)
    tool_used = Signal(str)

    @Slot(str)
    def process(self, message):
        try:
            response = brain.ask(
                message,
                on_tool=self._tool_callback,
            )

            self.finished.emit(response)

        except Exception as error:
            self.error.emit(str(error))

    def _tool_callback(self, tool_name, status):
        if status == "Running tool...":
            self.tool_used.emit(tool_name)


class LitaWindow(QMainWindow):

    def __init__(self):
        super().__init__()

        self.setWindowTitle("Lita")
        self.resize(1100, 700)
        self.setMinimumSize(800, 550)

        self.thread = None
        self.worker = None
        self.processing = False

        self._build_ui()
        self._apply_style()

    # =====================================================
    # UI
    # =====================================================

    def _build_ui(self):

        central = QWidget()
        self.setCentralWidget(central)

        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # -------------------------------------------------
        # TOP BAR
        # -------------------------------------------------

        top_bar = QFrame()
        top_bar.setObjectName("topBar")
        top_bar.setFixedHeight(70)

        top_layout = QHBoxLayout(top_bar)
        top_layout.setContentsMargins(25, 0, 25, 0)

        title = QLabel("LITA")
        title.setObjectName("title")

        self.status = QLabel("●  ONLINE")
        self.status.setObjectName("status")

        top_layout.addWidget(title)
        top_layout.addStretch()
        top_layout.addWidget(self.status)

        main_layout.addWidget(top_bar)

        # -------------------------------------------------
        # CHAT
        # -------------------------------------------------

        self.chat_area = QTextEdit()
        self.chat_area.setObjectName("chatArea")
        self.chat_area.setReadOnly(True)

        self._show_welcome()

        main_layout.addWidget(self.chat_area)

        # -------------------------------------------------
        # INPUT
        # -------------------------------------------------

        input_container = QFrame()
        input_container.setObjectName("inputContainer")
        input_container.setFixedHeight(100)

        input_layout = QHBoxLayout(input_container)
        input_layout.setContentsMargins(
            20,
            18,
            20,
            18,
        )
        input_layout.setSpacing(12)

        self.input_box = QLineEdit()
        self.input_box.setObjectName("inputBox")
        self.input_box.setPlaceholderText(
            "Message Lita..."
        )

        self.input_box.returnPressed.connect(
            self.send_message
        )

        self.send_button = QPushButton("SEND")
        self.send_button.setObjectName("sendButton")
        self.send_button.setFixedWidth(110)

        self.send_button.clicked.connect(
            self.send_message
        )

        input_layout.addWidget(self.input_box)
        input_layout.addWidget(self.send_button)

        main_layout.addWidget(input_container)

    # =====================================================
    # WELCOME
    # =====================================================

    def _show_welcome(self):

        self.chat_area.clear()

        self._append_message(
            "LITA",
            "Your local AI assistant is ready.",
        )

    # =====================================================
    # SEND
    # =====================================================

    def send_message(self):

        if self.processing:
            return

        message = self.input_box.text().strip()

        if not message:
            return

        self._append_message(
            "YOU",
            message,
        )

        self.input_box.clear()

        self.processing = True

        self.input_box.setEnabled(False)
        self.send_button.setEnabled(False)

        self._set_status(
            "●  THINKING",
            "thinkingStatus",
        )

        self._start_worker(message)

    # =====================================================
    # WORKER
    # =====================================================

    def _start_worker(self, message):

        self.thread = QThread()
        self.worker = BrainWorker()

        self.worker.moveToThread(self.thread)

        self.thread.started.connect(
            lambda: self.worker.process(message)
        )

        self.worker.finished.connect(
            self._brain_finished
        )

        self.worker.error.connect(
            self._brain_error
        )

        self.worker.tool_used.connect(
            self._tool_used
        )

        self.worker.finished.connect(
            self.thread.quit
        )

        self.worker.error.connect(
            self.thread.quit
        )

        self.thread.finished.connect(
            self._cleanup_worker
        )

        self.thread.start()

    # =====================================================
    # TOOL STATUS
    # =====================================================

    @Slot(str)
    def _tool_used(self, tool_name):

        self._set_status(
            f"●  USING {tool_name.upper()}",
            "thinkingStatus",
        )

    # =====================================================
    # RESPONSE
    # =====================================================

    @Slot(str)
    def _brain_finished(self, response):

        self._append_message(
            "LITA",
            response,
        )

        self.processing = False

        self.input_box.setEnabled(True)
        self.send_button.setEnabled(True)

        self._set_status(
            "●  ONLINE",
            "status",
        )

        self.input_box.setFocus()

    # =====================================================
    # ERROR
    # =====================================================

    @Slot(str)
    def _brain_error(self, error):

        self._append_message(
            "LITA",
            "Something went wrong:\n\n" + error,
        )

        self.processing = False

        self.input_box.setEnabled(True)
        self.send_button.setEnabled(True)

        self._set_status(
            "●  ONLINE",
            "status",
        )

        self.input_box.setFocus()

    # =====================================================
    # CLEANUP
    # =====================================================

    def _cleanup_worker(self):

        if self.worker is not None:
            self.worker.deleteLater()

        if self.thread is not None:
            self.thread.deleteLater()

        self.worker = None
        self.thread = None

    # =====================================================
    # MESSAGE DISPLAY
    # =====================================================

    def _append_message(
        self,
        sender,
        message,
    ):

        safe_message = self._escape_html(
            str(message)
        )

        safe_message = safe_message.replace(
            "\n",
            "<br>",
        )

        if sender == "YOU":
            sender_color = "#7da2ff"
        else:
            sender_color = "#ffffff"

        self.chat_area.append(
            f"""
            <div style="
                margin-top: 22px;
                margin-bottom: 6px;
            ">

                <div style="
                    color: {sender_color};
                    font-weight: 600;
                    font-size: 13px;
                ">
                    {sender}
                </div>

            </div>

            <div style="
                color: #d7dee7;
                font-size: 15px;
                line-height: 1.6;
                margin-bottom: 18px;
            ">
                {safe_message}
            </div>
            """
        )

        self._scroll_to_bottom()

    # =====================================================
    # HELPERS
    # =====================================================

    @staticmethod
    def _escape_html(text):

        return (
            text
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )

    def _scroll_to_bottom(self):

        scrollbar = self.chat_area.verticalScrollBar()

        scrollbar.setValue(
            scrollbar.maximum()
        )

    def _set_status(
        self,
        text,
        object_name,
    ):

        self.status.setText(text)
        self.status.setObjectName(object_name)

        self.status.style().unpolish(
            self.status
        )

        self.status.style().polish(
            self.status
        )

    # =====================================================
    # STYLE
    # =====================================================

    def _apply_style(self):

        self.setStyleSheet(
            """
            QMainWindow {
                background-color: #0b0f14;
            }

            QWidget {
                background-color: #0b0f14;
                color: #e6edf3;
                font-family: "Segoe UI";
            }

            #topBar {
                background-color: #111720;
                border-bottom: 1px solid #202936;
            }

            #title {
                font-size: 24px;
                font-weight: 700;
                color: #ffffff;
            }

            #status {
                font-size: 12px;
                font-weight: 600;
                color: #63d471;
            }

            #thinkingStatus {
                font-size: 12px;
                font-weight: 600;
                color: #7da2ff;
            }

            #chatArea {
                background-color: #0b0f14;
                border: none;
                padding: 30px;
                font-size: 15px;
                color: #d7dee7;
            }

            #inputContainer {
                background-color: #111720;
                border-top: 1px solid #202936;
            }

            #inputBox {
                background-color: #0b0f14;
                border: 1px solid #303b4a;
                border-radius: 10px;
                padding: 12px 16px;
                color: #ffffff;
                font-size: 15px;
            }

            #inputBox:focus {
                border: 1px solid #5b8cff;
            }

            #inputBox:disabled {
                color: #6f7b8a;
            }

            #sendButton {
                background-color: #5b8cff;
                border: none;
                border-radius: 10px;
                color: white;
                font-size: 13px;
                font-weight: 700;
            }

            #sendButton:hover {
                background-color: #709bff;
            }

            #sendButton:pressed {
                background-color: #416fd6;
            }

            #sendButton:disabled {
                background-color: #303b4a;
                color: #788493;
            }
            """
        )

    # =====================================================
    # CLOSE
    # =====================================================

    def closeEvent(self, event):

        if self.thread is not None:
            if self.thread.isRunning():
                self.thread.quit()
                self.thread.wait(2000)

        event.accept()


def main():

    app = QApplication(sys.argv)

    app.setApplicationName("Lita")

    app.setFont(
        QFont(
            "Segoe UI",
            10,
        )
    )

    window = LitaWindow()
    window.show()

    sys.exit(
        app.exec()
    )


if __name__ == "__main__":
    main()