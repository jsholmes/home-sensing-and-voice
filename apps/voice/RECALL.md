# Remembering a prior conversation

Run `.venv/bin/python apps/voice/demo_recall.py` after setup. The demo writes an invented summary to a temporary SQLite file, closes it, starts a fresh session eight simulated hours later and picks a song. A correction changes the suggestion. Deleting the record removes the suggestion. No API, speaker, music service or household account is involved.

## Trust and lifetime

- Only an operator-approved summary should reach `remember`. There is no passive capture. The voice bridge does not import this module. Keep live retention disabled.
- A trusted caller must supply fresh `Access` for each operation. The caller owns authentication, consent and the availability of a private output channel. Never accept those assertions from a model or spoken request. A guessed speaker alone has no authority. Only a single candidate matching an independently authenticated principal on a private channel can use private memory. A shared speaker is public.
- Each site and principal has a separate namespace. Session focus stores a topic, never its summary. A new conversation, a change of scope, an unclear speaker or a failed lookup loses focus. Restarted sessions need an explicit topic.
- The store holds short summaries with their original source turn, creation time, expiry and optional most recent correction ID. Pass an explicit positive TTL in seconds, up to 365 days in this prototype. Corrections keep the original expiry. Expired entries cannot be read. Authorized reads and writes sweep expired rows. There is no background worker.
- Distinct summaries for one topic produce a conflict. Clarify before using either. Retrieval currently uses explicit topic IDs and exact text equality. A summary is historical evidence and must never substitute for a current sensor reading.

## Operator limits

The `Store` protocol can be replaced. Its SQLite implementation takes a dedicated connection owned by the caller. Keep the backend private to the trusted service. Corrections replace the old summary. Deletion removes a specific source in the current scope. Backups, other summaries, filesystem history and external copies require their own retention policy. The database is plain SQLite. Do not use it for real personal data without storage protection and a deletion plan.

The demo's song selector is a fixture. Topic selection, consent, authentication, private delivery, semantic retrieval and live speech integration remain separate work. To roll back, stop using the offline module. The demo cleans up its temporary database on normal exit.
