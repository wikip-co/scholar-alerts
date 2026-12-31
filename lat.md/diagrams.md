# scholar-alerts diagrams

Follow [[operation|the operating guide]] alongside these views. The [editable gallery](https://github.com/wikip-co/scholar-alerts/tree/main/docs/diagrams) includes the source models and verification notes.

## Architecture

Identify the inputs, local processing and external dependencies.

![scholar-alerts Architecture](../docs/diagrams/architecture.png)

## Flow and failure paths

Follow a successful operation and its early exits.

![scholar-alerts Flow and failure paths](../docs/diagrams/flow.png)

## Module dependencies

Locate the code responsible for each handoff.

![scholar-alerts Module dependencies](../docs/diagrams/modules.png)

## Command entry points

Match the command or control to its implementation.

![scholar-alerts Command entry points](../docs/diagrams/cli.png)

## State machine

Check when the operation can finish or require intervention.

![scholar-alerts State machine](../docs/diagrams/lifecycle.png)

## Checked statechart

Inspect the modeled transitions alongside the bounded verification report.

![scholar-alerts Checked statechart](../docs/diagrams/statechart.png)
