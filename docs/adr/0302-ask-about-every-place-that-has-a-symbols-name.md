---
status: accepted
date: 2027-01-02
---

# Ask about every place that has a Symbol's name

The Code Map takes its Links from a language server
([ADR 0270](0270-show-how-a-checkouts-code-fits-together-beside-its-declared-work.md)).
A server's list of the uses of a name is silent about some. ty leaves out a use
where it does not know the type of what the name is of, and a use in code it takes
to be unreachable, such as what follows an `isinstance` it believes cannot hold.
Nothing in its answer says so. A person who reads that a function has no callers,
and deletes it, would be misled by exactly these
([#1019](https://github.com/ned2/dashpot/issues/1019)).

## Decision

**Every place that has the name is asked about.** Dashpot searches the text of
each file of the checkout for the Focus's name. Where an import gives it another
name, every file is searched for that one too, since a package can export it so. It
parses the files that have one, and asks the server what the name stands for at
each place that could be a use and that the server did not list. A method or field
is looked for only after a dot. There are three answers:

- It is the Focus. That is a use like any other.
- It is something else, in the checkout or outside it. That is nothing.
- The server cannot say, or leads only to an import of what cannot be found. That
  is a Possible Use. It is shown apart from the uses that were found.

**Places that only declare a name are no use.** An import, a list of exported
names and a `global` statement name a function without using it. They are not
shown, and every Function Map says so.

**Each place is asked about by itself.** Two places with the same text in one
function can stand for two things, as a loop's variable does in two loops.

**What the Focus itself uses is counted where the server cannot say.** A parameter
that is called has no name in the checkout to list, so the number of such calls
and names is given.

## Considered and rejected

- **Only what the server lists.** It is shorter, and wrong about what is unused.
- **Taking every place with the name for a use.** Most places with a common name,
  such as `run`, are of something else.
- **Asking once for all places in a function with the same text.** The prototype
  did, for speed. In one of Dashpot's own classes it gave six fields of one class
  as those of another.

## Consequences

- A Focus with a common name costs a question for each place that has it.
- Code with few annotations has many Possible Uses, and most are of something else.
- A use that only has the name in a string, as `getattr` can, or not at all, as a
  framework's, is still not found. Nor are some keyword arguments and patterns. Each
  Function Map says so.
- A call through a `Protocol` is a use of the Protocol's method. A class can fit one
  without naming it, and its own method then shows no such use, which its Function
  Map says too.
