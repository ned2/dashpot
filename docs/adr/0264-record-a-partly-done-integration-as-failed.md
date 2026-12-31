---
status: accepted
date: 2027-01-01
---

# Record a partly done integration as failed

`dashpot integrate` can write or remove some of a harness's integration and then
fail at the rest. The Event Log recorded that in two ways. Of one harness, it was
`refused`, as
[ADR 0110](0110-check-every-integrate-destination-before-writing-and-carry-on-past-a-failed-write.md)
decided for an installation and
[ADR 0130](0130-write-integrates-configuration-where-each-harness-reads-it.md)
for a removal. Across harnesses it was `failed`, unless another harness was
refused, as
[ADR 0111](0111-integrate-several-harnesses-and-every-integrated-one-in-one-command.md)
decided. Since [#972](https://github.com/ned2/dashpot/issues/972) the difference
shows: **Errors only** and `dashpot events --errors-only` keep a failed command
and leave out a refused one, so they hid the same event of one harness and kept
it of two ([#997](https://github.com/ned2/dashpot/issues/997)).

## Decision

**A command that left any harness partly done is `failed`**, whether it named
one harness or several, installed or removed, and even when it refused another
harness. A refused harness is left as it was, so a command that refused some and
left none partly done stays `refused`, also where it integrated others.

**Partly done means that a step failed once the steps had begun**, whatever the
others did. A removal whose one unreadable hooks file is all there was to remove
changes nothing and is `failed` all the same, as an installation across harnesses
whose every write failed already was. Something was attempted and did not work,
which is what the filter looks for, and nothing was refused beforehand. An
installation refused by its checks, or a command refused for its arguments or its
publisher, has begun no step and stays `refused`. The action says what the
command set out to do, so a failed one records it even where nothing changed.

**The rest of the event keeps what it had.** Of one harness it still names the
harness and the error type, `IncompleteIntegrationError` or
`IncompleteRemovalError`, and now the action too, `installed` or `removed`, as
the event across harnesses does. Across harnesses it still counts those refused.
What the command prints and its exit status, 2, are unchanged.

**The command says so, not the class of its error.** It marks its outcome as
partly done, a mark of its own beside the one a Cleanup or `work stop` sets for
work left undone. No other command's recorded result changes.

## Considered options

- **Let work left undone outrank a refusal for every command.** Rejected. A
  Cleanup that refused a target left it in place as well, and is recorded as
  `refused`.
- **Record `refused` across harnesses too.** Rejected. It would hide a
  half-written integration from the filter meant to find it.
- **Make the incomplete errors something other than a refusal.** Rejected. They
  stay `IntegrationError`s, so that a caller who handles a refusal still ends
  the command with its message and not with a traceback.

## Consequences

- Amends ADR 0110, ADR 0111 and ADR 0130, each only in the result recorded.
- An event recorded before this change keeps its old result.
