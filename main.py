from core.model import ask_lita


def main():
    print("=" * 50)
    print("LITA")
    print("Local AI Assistant")
    print("Type 'exit' to quit.")
    print("=" * 50)

    while True:
        try:
            user_input = input("\nYou: ").strip()

            if not user_input:
                continue

            if user_input.lower() in {"exit", "quit"}:
                print("\nLita: Shutting down.")
                break

            ask_lita(user_input)

        except KeyboardInterrupt:
            print("\n\nLita: Shutting down.")
            break

        except Exception as error:
            print(f"\nLita error: {error}")


if __name__ == "__main__":
    main()