# High-level diagram

The whiteboard "Incident triage: a multi-agent system", exported as an SVG and shown below. It includes every section of the board: the Kubernetes and OpenTelemetry platform, the triage flow, the four design concerns (state, tool permissions, failure, loops), Redis checkpointing, how the on-call stays in the loop, how it reaches Slack, and the crash-looping pod example.

![Incident triage: a multi-agent system](images/whiteboard.svg)

If your viewer does not render SVG, use the PNG copy: [whiteboard.png](images/whiteboard.png). The SVG itself is [whiteboard.svg](images/whiteboard.svg) (it scales without losing detail and can be opened in a browser).

## How to read it

- **Peach boxes** can change production (Human gate, Executor, and the resume step after approval).
- **Blue bar** is the incident record, the single append-only source of truth.
- **White boxes** are everything else.
- **Solid arrows** are the main flow. **Dashed arrows** are the capped loops: critic back to supervisor (max 3 rounds) and verify back to supervisor (max 2 retries).
- **Dashed containers** group a section of the design.

## Related docs

[README](README.md) · [Architecture](docs/02-architecture.md) · [State and checkpointing](docs/03-state-and-checkpointing.md) · [Tool gateway](docs/04-tool-gateway-and-permissions.md) · [Failure and loops](docs/05-failure-handling-and-loops.md) · [Slack](docs/06-slack-and-human-in-the-loop.md) · [Crash-loop example](docs/08-example-crash-looping-pod.md)
