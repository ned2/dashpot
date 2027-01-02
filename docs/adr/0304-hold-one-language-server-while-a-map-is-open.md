---
status: amended
date: 2027-01-02
amended-by: 0299-run-one-language-server-from-the-dashboard-and-see-it-end.md, 0306-go-from-the-imports-to-a-function-and-back-in-one-widget.md
---

# Hold one language server while a map is open, and a new one after any change

`dashpot map FILE:LINE` opens a map to move over
([#1019](https://github.com/ned2/dashpot/issues/1019)). Each step needs the
answers of a language server, and starting one for each would read the checkout
again every time. People edit the code while the map is open, and the dashboard is
to hold the same map later.

## Decision

**A reader holds one server.** `LinkReader` in
[`codeflow/reader.py`](../../src/dashpot/codeflow/reader.py) keeps one language
server, and what it answered, from one read to the next. It looks at the size and
time of every file of the checkout before each answer, and again after asking the
server. After any change it drops all it holds and starts a new server, and a read
that files changed under starts again. An entry of a map from before a change does
not open until that map is read again. So one map never holds links of two states of
the code.

**What a person asks for goes first.** Neighbours are read ahead one at a time, up
to a limit, and give way to any key that needs an answer. An entry not read yet
says so, and is never shown as leading nowhere.

**A map on the screen is not replaced unasked.** It says that files changed, and is
read again when a person asks, with what they had opened and selected, since a
picture that moves by itself loses their place.

**The widget owns its reader.** `FunctionMapView` closes the reader when it is
removed, which stops the server even in the middle of a question. It asks nothing of
the app around it: `dashpot map` and the dashboard can hold the same widget.

**A failure stays in the map.** A server that stops or does not answer is stopped,
said, and replaced at the next read. Only what is wrong before the map opens, such as
a line with no function or no ty on `PATH`, ends the command.

## Considered and rejected

- **Telling the server of each edit.** The protocol has messages for it, but the
  server answers from its own state while the files are read from disk, and the two
  could differ without a sign. A new server costs one start after an edit.
- **Watching the files.** It needs a dependency or a timer, to replace a map that a
  person may be reading.

## Consequences

- Amended by
  [ADR 0299](0299-run-one-language-server-from-the-dashboard-and-see-it-end.md)
  ([#1019](https://github.com/ned2/dashpot/issues/1019)): a server that nothing is asked
  of for ten minutes is stopped, and the next question starts another.
- Amended by
  [ADR 0306](0306-go-from-the-imports-to-a-function-and-back-in-one-widget.md)
  ([#1019](https://github.com/ned2/dashpot/issues/1019)): where `FunctionMapView` is
  one step of a larger widget, that widget owns the reader, and all its steps share
  it.
- A key can wait up to three seconds for a question that is being read ahead. The
  server is then stopped and a new one started, which takes longest in a large
  checkout.
- After an edit, the next step waits for a server to start and read the checkout.
- Each read looks at every source file of the checkout, which takes longer in a
  larger one.
