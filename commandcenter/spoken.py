"""A durable voice-origin marker, kept in the agent transcript but hidden by the chat."""

PREFIX = "(Dictated by voice. Some words may be misheard. Read for meaning.)"


def message(text):
    return text if text.startswith(PREFIX + "\n") else PREFIX + "\n" + text
