"""A scripted music follow-up with synthetic summaries and a temporary store."""

import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

if __package__:
    from .recall import Access, Conversation, Recall, SQLiteStore
else:
    from recall import Access, Conversation, Recall, SQLiteStore

TOPIC = "studio.mood"
SONGS = {"chilly": "Winter", "hot": "Summer"}


def suggest(result: Recall) -> str:
    """A deterministic stand-in for a model. Never infer a live temperature."""
    if result.status == "conflict":
        return "Which conversation did you mean?"
    if result.memory is not None:
        for mood, title in SONGS.items():
            if mood in result.memory.summary.split():
                return f"You described a {mood} studio earlier. Try Vivaldi's {title}."
    return "What mood do you have in mind?"


def replay() -> list[str]:
    reader = Access("demo", "reader", ("reader",), private_output=True)
    lines = []
    with tempfile.TemporaryDirectory() as root:
        path = Path(root) / "demo.sqlite"
        with closing(sqlite3.connect(path)) as db:
            first = Conversation(SQLiteStore(db), clock=lambda: 1000)
            first.remember(
                reader,
                TOPIC,
                "The studio felt chilly this morning.",
                source="turn1",
                ttl=86400,
            )
            lines.append("Morning · " + first.recall(reader).memory.summary)
        # End the connection and drop session state before looking up a topic.
        with closing(sqlite3.connect(path)) as db:
            later = Conversation(SQLiteStore(db), clock=lambda: 1000 + 8 * 3600)
            lines.append(
                "Eight hours later · Pick a song for that earlier studio conversation."
            )
            lines.append(
                "Unknown speaker · " + suggest(later.recall(Access("demo"), TOPIC))
            )
            answer = later.recall(reader, TOPIC)
            lines.append("Private reply · " + suggest(answer))
            lines.append("Source · " + answer.memory.source)
            later.correct(
                reader, "turn1", "The studio felt hot this morning.", correction="turn2"
            )
            lines.append("After correction · " + suggest(later.recall(reader)))
            later.forget(reader, "turn1")
            lines.append("After deletion · " + suggest(later.recall(reader, TOPIC)))
    return lines


if __name__ == "__main__":
    print("\n".join(replay()))
