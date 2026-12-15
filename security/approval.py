import difflib
import uuid
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class ApprovalRequest:
    """The existing approval prompt expressed as transport-neutral data."""

    title: str
    old_content: str
    new_content: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    decision: str | None = None

    @property
    def kind(self) -> str:
        return "command" if self.title == "Terminal command" else "file_change"

    @property
    def diff(self) -> str:
        return "\n".join(
            difflib.unified_diff(
                self.old_content.splitlines(),
                self.new_content.splitlines(),
                fromfile=f"{self.title} (current)",
                tofile=f"{self.title} (proposed)",
                lineterm="",
            )
        )


ApprovalResolver = Callable[[ApprovalRequest], bool]
_approval_resolver: ContextVar[ApprovalResolver | None] = ContextVar(
    "approval_resolver",
    default=None,
)


def set_approval_resolver(
    resolver: ApprovalResolver | None,
) -> Token[ApprovalResolver | None]:
    """Set a resolver for the current synchronous runtime invocation."""
    return _approval_resolver.set(resolver)


def reset_approval_resolver(token: Token[ApprovalResolver | None]) -> None:
    _approval_resolver.reset(token)


def show_diff(path: str, old_content: str, new_content: str) -> None:
    diff = difflib.unified_diff(
        old_content.splitlines(),
        new_content.splitlines(),
        fromfile=f"{path} (current)",
        tofile=f"{path} (proposed)",
        lineterm="",
    )

    print("\n" + "=" * 70)
    print(f"LITA WANTS TO MODIFY: {path}")
    print("=" * 70)

    changes = list(diff)

    if not changes:
        print("No changes detected.")
    else:
        for line in changes:
            print(line)

    print("=" * 70)


_pre_approved: ContextVar[set[tuple[str, str, str]] | None] = ContextVar(
    "pre_approved",
    default=None,
)


def record_pre_approval(title: str, old_content: str, new_content: str) -> None:
    """Record that an approval was granted at runtime boundary so underlying tool does not double-prompt."""
    current = _pre_approved.get()
    item = (title, old_content, new_content)
    if current is None:
        _pre_approved.set({item})
    else:
        current.add(item)


def consume_pre_approval(title: str, old_content: str, new_content: str) -> bool:
    """Consume a pre-approved grant. Returns True if granted."""
    current = _pre_approved.get()
    if current is None:
        return False
    item = (title, old_content, new_content)
    if item in current:
        current.remove(item)
        return True
    return False


def clear_pre_approvals() -> None:
    """Clear all pending pre-approvals to prevent cross-task or stale authorization leakage."""
    _pre_approved.set(None)


_last_approval_id: ContextVar[str | None] = ContextVar(
    "last_approval_id",
    default=None,
)

_audit_logger: ContextVar[Any | None] = ContextVar(
    "approval_audit_logger",
    default=None,
)


def set_audit_logger(logger: Any | None) -> Token[Any | None]:
    return _audit_logger.set(logger)


def reset_audit_logger(token: Token[Any | None]) -> None:
    _audit_logger.reset(token)


def get_last_approval_id() -> str | None:
    return _last_approval_id.get()


def set_last_approval_id(approval_id: str | None) -> Token[str | None]:
    return _last_approval_id.set(approval_id)


def request_approval(
    path: str,
    old_content: str,
    new_content: str,
) -> bool:
    if consume_pre_approval(path, old_content, new_content):
        return True

    request = ApprovalRequest(path, old_content, new_content)
    _last_approval_id.set(request.id)

    audit = _audit_logger.get()
    if audit is not None:
        try:
            audit.record_step(
                event_type="approval_requested",
                step_id=0,
                tool="request_approval",
                arguments={"title": path, "kind": request.kind},
                status="blocked",
                result=f"Approval requested for {path}",
                approval_status="requested",
                approval_id=request.id,
                synthetic=True,
            )
        except Exception:
            pass

    resolver = _approval_resolver.get()

    if resolver is not None:
        approved = resolver(request)
        decision = request.decision or ("approved" if approved else "rejected")
    else:
        show_diff(
            path,
            old_content,
            new_content,
        )
        answer = input("\nApply this change? [y/N]: ").strip().lower()
        approved = answer in {"y", "yes"}
        decision = "approved" if approved else "rejected"
        request.decision = decision

    if audit is not None:
        try:
            audit.record_step(
                event_type="approval_resolved",
                step_id=0,
                tool="request_approval",
                arguments={"title": path, "kind": request.kind},
                status="resolved",
                result=f"Approval resolved: {decision}",
                approval_status=decision,
                approval_id=request.id,
                decision=decision,
                synthetic=True,
            )
        except Exception:
            pass

    return approved

