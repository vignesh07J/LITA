from core.brain import brain


def ask_lita(user_message: str) -> str:
    return brain.ask(user_message)