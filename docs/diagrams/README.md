# scholar-alerts diagrams

A message can contribute multiple article records. The inbox and the triage queue have separate identities.

[Source entry point](../../src/scholar_alerts/store.py) · [Research atlas](https://agent.wikip.co/research-controller-and-repository-atlas/) · Reviewed December 31, 2026

[Architecture](#architecture) · [Flowchart](#flowchart) · [State machine](#state-machine) · [CLI architecture](#cli-architecture) · [Module map](#module-map) · [Checked statechart](#checked-statechart)

## Architecture

[![scholar-alerts — Components and information flow](architecture.png)](architecture.svg)

[Open SVG](architecture.svg) · [Editable source](architecture.json)

## Flowchart

[![scholar-alerts — Decisions in a single operation](flow.png)](flow.svg)

[Open SVG](flow.svg) · [Editable source](flow.mmd)

## State machine

[![scholar-alerts — Events that change the lifecycle state](lifecycle.png)](lifecycle.svg)

[Open SVG](lifecycle.svg) · [Editable source](lifecycle.mmd)

## CLI architecture

[![scholar-alerts — Entry points, clients and outputs](cli.png)](cli.svg)

[Open SVG](cli.svg) · [Editable source](cli.json)

## Module map

[![scholar-alerts — Selected dependencies and file relationships](modules.png)](modules.svg)

[Open SVG](modules.svg) · [Editable source](modules.json)

## Checked statechart

[![scholar-alerts — One bounded decision with explicit failure paths](statechart.png)](statechart.svg)

[Open SVG](statechart.svg) · [Editable source](statechart.mmd)

The MailPath model only reaches “Message stored” when the prerequisite (newMessage) and the final check both hold. It treats external results as inputs and omits process crashes and concurrent writers. TLC checks this abstraction. Run the code tests separately.

[TLA+ model](MailPath.tla) · [Config](MailPath.cfg) · [View](MailPath.mjs) · [TLC report](verification.txt)

Generated with [diagram-generator](https://github.com/anthonyrussano/diagram-generator/tree/6d75738) using spec, Mermaid and the integrated statechart runtime.
