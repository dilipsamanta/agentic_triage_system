# High-level diagram

The whiteboard "Incident triage: a multi-agent system", exported as an SVG. It includes every section of the board: the Kubernetes and OpenTelemetry platform, the triage flow, the four design concerns (state, tool permissions, failure, loops), Redis checkpointing, how the on-call stays in the loop, how it reaches Slack, and the crash-looping pod example.

![Incident triage: a multi-agent system](../images/whiteboard.svg)

If your viewer does not render SVG, use the PNG copy: [whiteboard.png](../images/whiteboard.png). The SVG itself is [whiteboard.svg](../images/whiteboard.svg) (it scales without losing detail and can be opened in a browser).

## How to read it

- **Peach boxes** can change production: the Human gate, the Executor, and the step that resumes the graph after approval.
- **Blue bar** is the incident record, the shared state.
- **White boxes** are everything else.
- **Solid arrows** are the main flow. **Dashed arrows** are the capped loops (caps in [Failure handling and loops](05-failure-handling-and-loops.md)).
- **Dashed containers** group a section of the design.

For what each component does, see [Architecture](02-architecture.md). For the full list of documents, see the [README](../README.md).
