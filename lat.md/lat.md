# scholar-alerts

Track mail separately from the articles it mentions. A repeated alert can point to a paper already in the queue.

## Operating rule

Keep human triage when a later message repeats a paper. Filter stored identifiers before applying a sync limit. Commit each small batch before waiting on another mail request.

Start at [[src/scholar_alerts/store.py#AlertStore]]. See the [system handbook](https://wikip-co.github.io/wikip-research-project/) for handoffs and [component diagrams](https://github.com/wikip-co/scholar-alerts/tree/main/docs/diagrams) for the local flow.

## Verification

Compare the number of new message IDs with the number of article records. Replay a duplicate fixture and inspect the previous selection.

Follow [[tests/test_store.py]] for the corresponding check or workflow.

## Explore

Trace one operation across the commands and the component diagrams.

- [[operation|From inbox to queue]]
- [[diagrams|Architecture and behavior]]
- [All components](https://wikip-co.github.io/wikip-research-project/repositories/)
