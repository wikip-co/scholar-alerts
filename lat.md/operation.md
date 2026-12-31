# From inbox to queue

Start in [[src/scholar_alerts/cli.py]].

The sync command uses the mail transport. For a saved fixture, use parse to inspect markup without writing SQLite or import-eml against an isolated database to exercise ingestion. Keep mailbox access separate from parser tests.

[[src/scholar_alerts/parser.py]] identifies the alert topic and candidate links. [[src/scholar_alerts/identity.py]] supplies the keys used to compare records. The same paper may appear in multiple messages. An article queue row and the incoming message that mentioned it have different lifetimes.

## Troubleshooting and verification

Use [[src/scholar_alerts/store.py#AlertStore]] to trace existing_message_ids, ingest_messages and query_articles in order.

Compare stats before and after replaying one message. If counts rise twice, inspect transport filtering and key normalization before changing scoring.

Triage records an editorial preference. A later alert should retain it. Marking a paper processed can affect sibling alerts. Check the DOI and disposition first. A completed capture alone does not establish publication.

See [[diagrams|the system views]] and [[lat|the component overview]].
