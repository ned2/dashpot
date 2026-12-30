---
status: research
date: 2026-12-30
---

# Tools for exploring code structure from the terminal

A survey for [Issue #910](https://github.com/ned2/dashpot/issues/910), the spike of
a navigable terminal map of code structure. Scope: on-demand, focused pictures
of calls and imports, used from tmux, for a codebase with a Python backend and a
TypeScript/React frontend. Whole-repository maps are out of scope; the wider
landscape is in
[Explorable maps and micro-worlds](../design-research/track-explorable-maps.md).

Stars, releases and last commits were read from the GitHub, PyPI and npm APIs on
2026-12-30. **Of the shortlisted tools, only Callmap was tried**: the others'
behaviour comes from each project's docs and source. Callmap and a few engines
were run, as [Checks run here](#checks-run-here) says. Points marked
*unconfirmed* could not be checked, and points marked *judgement* are opinions.

## Answer

**Build a thin terminal explorer on existing engines.** (*Judgement.*) Callmap's
layout, the closest to what is wanted, was tried first and liked.

The needs are: (1) calls into and out of a function, (2) import chains,
including the path by which A imports B, (3) moving through the picture, reading
code and opening an editor at the line, and (4) ideally, change marks and links
from a frontend call to its backend endpoint.

- **No tool found does all four for Python and TypeScript, in a terminal or a
  browser.**
- **Need 1 is solved inside editors.** Emacs 31.1 has it built in. Callmap, for
  Neovim, is almost exactly the layout we would have built.
- **Need 2 is solved only as commands and libraries.** `grimp` and
  `fallow trace --path` each answer "how does A import B" for one language.
  No interactive terminal view of that was found.
- **Need 4 is solved best in the browser**, by srcly (changes) and flowsegul
  (changes and frontend-to-FastAPI links).

So the part worth building is small: one screen that joins calls, imports,
paths and changes, and opens the editor. The analysis need not be written.

### Shortlist

| # | Tool | Use it as | Deciding reason |
|---|---|---|---|
| 1 | **Eglot call hierarchy** (Emacs 31.1) | Adopt now, in Emacs | Built in, resolves by type through the language server, handles both languages, jumps in the editor. It is a tree with no code preview, imports or changes. |
| 2 | **[Callmap](https://github.com/TylerIllman/Callmap)** (Neovim) | Tried; copy its design | Callers left, function in the middle, callees right, code always visible. MIT. Needs Neovim; six commits and one star. |
| 3 | **[Graph-It-Live's `graph-it`](https://github.com/magic5644/Graph-It-Live)** (terminal) | Try as the no-build option | The only interactive terminal tool found with calls, imports and branch review for both languages. Active and MIT. Its results are navigable text, not a graph. |
| 4 | **[srcly](https://github.com/byronwall/srcly)** (browser) | Adopt if a browser tab is acceptable | One `uvx` command; focused import, symbol and data-flow graphs, plus branch, PR and worktree comparison. MIT and very active. |
| 5 | **[flowsegul](https://github.com/hackertehlike/flowsegul)** (browser) | Try only if the backend is FastAPI | The only visual tool found that joins React requests to FastAPI routes and shows the diff in the flow. **It has no licence**, so its code can't be reused. |

Runner-up: [viz](https://github.com/KayraBulbul/viz), a call tree with live
preview for Emacs and Neovim. It adds the preview Eglot lacks, but was created
on 2026-12-19 and starts from name matching.

### If we build

*Judgement throughout.*

- **Screen:** Callmap's layout, with a switch between Calls and Imports, and a
  "path from A to B" prompt. Enter refocuses; another key opens the editor.
- **Toolkit:** Textual, with nodes in columns. A focused view needs no general
  graph layout. Choose Rust with rataflow only if free-form graphs matter.
- **Calls:** the call hierarchy of ty, with basedpyright as the fallback, and of a
  TypeScript language server. Add references, for functions passed as values.
- **Imports and paths:** `ruff analyze graph` or grimp for Python; fallow or the
  TypeScript compiler for the frontend. Search the merged edge list ourselves.
- **Changes:** `git diff` line ranges matched against the function ranges the
  language server returns.
- **Frontend to backend:** the OpenAPI operation ID, if the client is generated.
- **Where:** a Dashpot command beside the editor in tmux, with an engine that knows
  nothing of Issues or sessions.

#910 tests the calls and imports parts of this, for Python only. It leaves out
TypeScript, change marks and frontend links.

## The app that prompted this

**Not identified.** A screenshot of an unnamed app prompted the survey. It
shows a dark app with a `Layers | Groups` switch, a commit compared with a
Worktree, `All changes`, and file cards listing Defines, Uses and Used by.
Extended web searches, GitHub searches and checks of likely products found no
match. One GitHub code search failed with a server error and was not
repeated, so this is not proof that the app is unpublished.

Checked without a match: [Code Canvas](https://codecanvas.app),
[mind-expander](https://github.com/mbbill/mind-expander),
[moonframe](https://github.com/moonframehq/moonframe),
[agent-review](https://github.com/lakshmimsft/agent-review) and DiffGuardian.
The closest in spirit is [vdiff](https://github.com/jowi-dev/vdiff), a layered
graph of changed files with a terminal mode, but it reads only Rust and Elixir.

## Comparison

"Name" means calls are matched by syntax and name, so same-named methods can be
confused. "Type" means a language server or compiler resolves them.

### Terminal and in-editor tools

| Tool | Python + TS/React | Focused view | Path A→B | Opens editor at line | Changes | Source of graph |
|---|---|---|---|---|---|---|
| Eglot | Calls in both; no imports | Expandable tree, in/out/both | No | Yes, in Emacs | No | Type (LSP) |
| Callmap | Calls in both; no imports | Graph around one function, with preview | Only back to the centre | Yes, in Neovim | No | Type (LSP) |
| viz | Calls in both; no imports | Tree, either direction, with preview | No | Yes, in Emacs or Neovim | No | Name, plus LSP when attached |
| graph-it | Calls and imports in both | Text lists for one file or symbol | No file-to-file command found | Yes, with a wrapper (below) | `review-pr` | Syntax, plus declared types |
| [cymbal](https://github.com/1broseidon/cymbal) | Calls and imports in both | Printed Mermaid, DOT or JSON | None in its README | None in its README | `changed` | Name |
| [lachesis-ui](https://github.com/UnboundCompute/lachesis-ui) | Calls in both | Callers and callees with source | *Unconfirmed* | *Unconfirmed* | None seen | Own graph database |
| [peek](https://github.com/hariomlohardev/peek) | Imports; its trace is Python-only | File list and import graph | No | Yes, `$EDITOR` | None seen | Syntax |
| [MorphArch](https://github.com/onplt/MorphArch) | Imports only | Module clusters | No | *Unconfirmed* | Drift over history | Syntax |

| Tool | Install and platform | Licence | Privacy | Stars; release; last commit |
|---|---|---|---|---|
| Eglot | Built into Emacs 31.1 | GPL-3.0+ | Local server only | Part of Emacs |
| Callmap | Neovim 0.11+ plugin | MIT | Local server only | 1; none; 2026-11-13 |
| viz | Cargo build from Git; Emacs 30.1+ or Neovim 0.10+ | MIT | No telemetry found in source | 6; none; 2026-12-29 |
| graph-it | npm, Node 22+ | MIT | Local. Daily npm version check, can be turned off. `query` can use an LLM | 64; 1.27.1, 2026-12-28; same day |
| cymbal | Homebrew or Go | MIT | Local. Update notice can be turned off | 381; 0.19.0, 2026-12-10; 2026-12-23 |
| lachesis-ui | Script; Linux and macOS, both architectures | UI MIT, engine AGPL-3.0+ | Local engine | 1; 0.1.1, 2026-08-21; 2026-08-24 |
| peek | PyPI `peek-code` | MIT | LLM use is opt-in | 3; 0.6.1, 2026-09-11; 2026-11-26 |
| MorphArch | `cargo install morpharch`, or a script | MIT | LLM use is optional | 6; 2.2.4, 2026-03-18; same day |

Details that matter:

- **Eglot:** the source in Emacs 31.1 defines `eglot-show-call-hierarchy`. A
  prefix argument asks for the direction, and nodes load when opened. Its default
  servers include basedpyright and `typescript-language-server`. A May 2025
  report, bug#78250, described a jump to the wrong place; whether it is fixed is
  *unconfirmed*.
- **Callmap:** the README names pyright, basedpyright and tsserver. It asks only
  [the first attached server that supports call hierarchy](https://github.com/TylerIllman/Callmap#limitations)
  and hides library calls by default.
- **graph-it:** the [CLI reference](https://github.com/magic5644/Graph-It-Live/blob/main/docs/CLI.md)
  documents `/callers`, `/trace`, `/check-dependencies` and `/review-pr`. Its
  `path` command crawls from one file; it does not join two. A method call is
  linked [only when the receiver's type is proven](https://github.com/magic5644/Graph-It-Live/blob/main/docs/features.md),
  so it misses calls rather than guessing.
- **graph-it and Emacs:** "Open in editor" deliberately skips terminal editors,
  and [the source](https://github.com/magic5644/Graph-It-Live/blob/main/src/cli/repl/resultsNavigation.ts)
  passes a line number only to commands named like VS Code (`-g file:line`). A
  small wrapper named `code` that opens a tmux window should work; this is
  inferred from the source.

### Browser and desktop tools

| Tool | Python + TS/React | Focused view | Changes | Opens editor | Install | Licence | Stars; release; last commit |
|---|---|---|---|---|---|---|---|
| srcly | Imports, symbols and data flow in both | One symbol: refs in and out | Refs, PR, worktree | VS Code link to the file | `uvx srcly` | MIT | 2; 1.31.0, 2026-12-24; 2026-12-29 |
| flowsegul | FastAPI + React | One endpoint or function, `--depth` | `--changed`, any range | None found | Clone; Python 3.6+, Node for React | **None** | 0; none; 2026-10-26 |
| [codeview](https://github.com/AbakahAlexander/codeview) | Both, but one index per language | Expand callers and callees | None found | None found | `pipx` from Git | MIT | 7; none; 2026-12-13 |
| [CoGraph](https://github.com/thraenbe/cograph) | Both | VS Code panel | Git colours | Yes, VS Code | Extension | MIT | 14; 1.4.4, 2026-11-12; 2026-12-01 |
| [CodeWizh](https://github.com/daemonctl/codewizh) | Both, among others | CLI queries, HTML report | *Unconfirmed* | None found | Script, Homebrew or pip; macOS arm64 and Linux | MIT | 1; 2.1.5, 2026-11-30; same day |

- **srcly** says it runs locally with
  [no account and no upload](https://github.com/byronwall/srcly#readme). Its
  `srcly path <function> "<question>"` lists the call chains that match a question,
  which is close to a path from A to B but starts from one function. No
  frontend-to-backend join is documented.
- **flowsegul** serves on `127.0.0.1` and writes one self-contained HTML file.
  GitHub reports no licence and the repository has no licence file. Its React
  mode needs the project's `typescript` package.
- **codeview** builds [SCIP](https://github.com/scip-code/scip) indexes. In a
  mixed repository it indexes
  [only the dominant language](https://github.com/AbakahAlexander/codeview/blob/main/docs/reference.md),
  so run it once per subproject.
- **CodeWizh** has a `path` command that takes both ends of a call path. The start
  can be an HTTP route, as in `path 'GET /records' Clean`. It is the only query for
  a call path from A to B that was found.

## Building blocks

### Checks run here

Run on 2026-12-30 on Ubuntu.

- **React calls:** typescript-language-server with TypeScript 6, on a four-file
  sample. Call hierarchy treats `<Card />` as a call to `Card`, in both
  directions, and follows component → hook → API function across files. The first
  answer took about 1 s.
- **What it missed:** a function passed as a prop (`onPick={pick}`) had no
  incoming calls. An explorer should add the server's plain references as a
  weaker "mentioned by" link.
- **Import paths:** grimp built the graph of a 216-module package in 0.02 s and
  returned the chain between two modules, and the line of a direct import.
- **Callmap:** run on Dashpot's own source with Neovim 0.13.0 and basedpyright. The
  layout was liked. It shows a function's file only once that function is selected,
  lists every test among the callers, and shortens long names. Refocusing means
  leaving the graph.
- **Python servers:** ty 1.5.0 and basedpyright 1.40.2 both found 66 callers of
  `run_command` in `src/dashpot/core/commands.py`, in 0.2 s and 1.9 s.
- **FastAPI dependencies:** neither server shows a caller for a function used only
  in `Depends(...)`. Both return the place as a reference.
- **Emacs:** 31.1 has `eglot-show-call-hierarchy`. It was not used
  on real code.

### Calls

| Engine | Finding |
|---|---|
| [basedpyright](https://github.com/DetachHead/basedpyright) 1.40.3 | Its [server source](https://github.com/DetachHead/basedpyright/blob/main/packages/pyright-internal/src/languageServerBase.ts) advertises call hierarchy. Release 1.40.2 was ready in about 1.8 s here, and lookups took up to 1.9 s. The fallback to ty. |
| [ty](https://docs.astral.sh/ty/features/language-server/) 1.5.0 | Lists `callHierarchy/*` as supported. Faster here, with the same callers on the function compared. Best default. |
| [Pyrefly](https://github.com/pyrefly-org/pyrefly) 1.5.3 | Has a [call hierarchy module](https://github.com/pyrefly-org/pyrefly/blob/main/pyrefly/lib/lsp/non_wasm/call_hierarchy.rs). Release notes say cross-file results now work without opening each file. |
| [typescript-language-server](https://github.com/typescript-language-server/typescript-language-server) 6.1.0 | Its [source](https://github.com/typescript-language-server/typescript-language-server/blob/master/src/lsp-server.ts) enables call hierarchy for TypeScript 3.8+. The match for a project on 5.9 or 6.0. |
| [TypeScript 7](https://github.com/microsoft/TypeScript) 7.1.2 | The native compiler is released, and includes [call hierarchy](https://github.com/microsoft/TypeScript/blob/main/tsc/internal/ls/callhierarchy.go). The server starts with `tsc --lsp --stdio`. |
| [PyCG](https://github.com/vitsalis/PyCG) 2.0.0 | Whole-package Python call graph, now in Rust. It publishes 0.936 precision and 0.884 recall inside packages, against recall of 0.416 to 0.503 for its 2021 version, pyan3 and JARVIS. A good cross-check. PyPI still has the old engine. |
| [pyan3](https://github.com/Technologicat/pyan) 2.10.0 | Active, but GPL-2.0 and one of those lower-recall tools. |
| [scip-python](https://github.com/sourcegraph/scip-python), [scip-typescript](https://github.com/sourcegraph/scip-typescript) | Maintained. [SCIP](https://github.com/scip-code/scip/blob/main/scip.proto) stores references, and enclosing ranges from which calls can be derived. Useful for a saved index; more work than live LSP. |

**Limit of all static engines:** they can miss calls made through dependency
injection, decorators, event handlers, task queues and JSX props. Show an
unresolved call as unresolved, not as absent.

### Imports and paths

| Engine | Finding |
|---|---|
| `ruff analyze graph` | Read Dashpot's 216 modules in 0.02 s. File edges only, no path query. |
| [grimp](https://grimp.readthedocs.io/en/stable/usage.html) 3.21 | `find_shortest_chain(importer, imported)` returns the module chain; `get_import_details` gives details of each direct import. BSD-2-Clause. Direct answer for Python. |
| [fallow](https://fallow.tools/docs/cli/trace/) 4.1.0 | `fallow trace --path FROM TO` gives the shortest TypeScript chain, with JSON output. Syntactic. Its "callers" are files that import a symbol, not calling functions. MIT, [local, telemetry opt-in](https://github.com/fallow-rs/fallow#readme). |
| [dependency-cruiser](https://github.com/sverweij/dependency-cruiser/blob/main/doc/cli.md) 18.9.1 | `--focus` with `--focus-depth`, `--reaches`, and `--affected <revision>` for changes. Prints DOT or Mermaid. The mature fallback for TypeScript. |
| [skott](https://github.com/antoine-coulon/skott), [madge](https://github.com/pahen/madge) | TypeScript import graphs. Madge's default branch last changed on 2024-08-05. |
| [Tach](https://github.com/tach-org/tach) | Python boundary rules. **`tach show --web` generates the graph remotely** from `tach.toml`; plain `tach show` writes DOT locally. |

### Drawing in a terminal

| Option | Selectable nodes | Finding |
|---|---|---|
| [Textual](https://github.com/Textualize/textual) 8.2.8 columns | Yes | Ordinary widgets give focus, scrolling and mouse support. Best fit for a focused view. |
| [netext](https://mahrz24.github.io/netext/user-guide/textual-widget/) 0.5.0 | By mouse | A Textual graph widget with node and edge click events. No keyboard handling was found in its widget source. |
| [rataflow](https://github.com/furkankly/rataflow) 0.2.0 | Yes | Rust/ratatui: arrow-key movement between nodes, layered layouts, custom node content. MIT, 219 stars. The strongest true graph widget. |
| [termaid](https://github.com/fasouto/termaid), [mermaid-ascii](https://github.com/AlexanderGrooff/mermaid-ascii), [beautiful-mermaid](https://github.com/lukilabs/beautiful-mermaid) | No | Static Mermaid as text. Good for `graph-it` or cymbal output. |
| [D2](https://d2lang.com/blog/ascii/) | No | `d2 in.d2 out.txt` prints text; its docs call this renderer alpha. |
| [Graphviz](https://graphviz.org/docs/outputs/kitty/) | No | `-Tkitty` draws a sharp image. Whether it works inside tmux is untested. |

### Frontend call to backend endpoint

1. **Generated client: use the OpenAPI operation ID.** FastAPI documents that
   [the client generator uses the operation ID](https://fastapi.tiangolo.com/advanced/generate-clients/)
   and shows how to set it from the route's function name. The join is then
   client method → operation ID → handler.
2. **Handwritten requests:** match HTTP method and path template. flowsegul does
   this for `fetch`, axios, useSWR and common wrappers, and for some generated
   clients.
   [stack-intel](https://github.com/ADolkun/stack-intel) (MIT, 3 stars) has
   `route_match` and `route_unmatched`, but as agent tools with no picture. Its
   `init` writes files into the repository, so start with `--dry-run`.

Both ready-made tools target FastAPI.

### Runtime traces

These show what really ran, including calls static analysis misses. They cover
only exercised code, so treat them as a second source.

| Tool | Use |
|---|---|
| [VizTracer](https://github.com/gaogaotiantian/viztracer) 1.1.1 | Python function timeline in the Perfetto browser UI. Best for exact call order. |
| [pyinstrument](https://pyinstrument.readthedocs.io/en/latest/guide.html) 5.1.4 | Sampled call tree, with a FastAPI recipe. Sampling skips fast calls, and the recipe profiles only `async def` routes. |
| [OpenTelemetry](https://opentelemetry.io/docs/zero-code/python/) with [Jaeger](https://www.jaegertracing.io/docs/latest/getting-started/) | Request spans across services, viewed locally. Shows service boundaries, not every function. |

## Ruled out

| Tool | Why |
|---|---|
| [Sourcetrail fork](https://github.com/petermost/Sourcetrail/releases), [NumbatUI](https://github.com/quarkslab/NumbatUI) | The fork's 2026.10 notes say "Remove Python support". NumbatUI's Python indexing is disabled. |
| [Code Canvas](https://codecanvas.app) | Paid for private repositories. Analysis is local, but its page says "the visualization is sent to the canvas". |
| [CodeBoarding](https://github.com/CodeBoarding/CodeBoarding), [Understand-Anything](https://github.com/KnowifyLab/Understand-Anything) | Architecture-level maps: static analysis finds the structure and an LLM describes it. Not focused call navigation. |
| [code-review-graph](https://github.com/tirth8205/code-review-graph), [codegraph](https://github.com/colbymchenry/codegraph) | Popular, but built to feed coding agents. codegraph has usage telemetry, with an off switch. |
| [emerge](https://github.com/glato/emerge) | Whole-codebase browser graph; last release 2024-07-12. |
| [CodeCompass](https://github.com/Ericsson/CodeCompass) | Web server aimed at large C/C++, C# and Python code; its description lists no TypeScript. |
| [tree-tui](https://github.com/getkono/tree-tui), [srev](https://github.com/ore-public/srev), [Glimpse](https://github.com/PixelKnightDev/Glimpse), [srcwalk](https://github.com/sting8k/srcwalk) | Directory view, diff viewer, code search and agent CLI: no interactive graph. |
| [import-cruiser](https://github.com/kevin91nl/import-cruiser), [callscope](https://github.com/areeebs/callscope), [pycodemap](https://github.com/cacrespo/pycodemap) | Python only. |
| [mellos-mapping](https://github.com/GuangminJu/mellos-mapping) | A terminal map, but of a design an agent declares, not of existing code. |
| [stack-graphs](https://github.com/github/stack-graphs), [code2flow](https://github.com/scottrogowski/code2flow) | GitHub no longer supports the first. The second last changed in January 2023 and doesn't list TypeScript. |
| codelens-tui, symgraph | No matching code explorer found under these names. |

## Trials

**Apart from Callmap and grimp, none of these has been run**, and Callmap was run
with a different settings file. They follow each project's docs, except where
marked. Use a disposable Worktree. Pick one function and one import question whose
answers you already know, and count wrong or missing edges.

The pass conditions were written to decide whether to build anything. Since then
Callmap's layout was tried and liked, and #910 was opened to test building one. The
rest remain useful for comparison.

**1. Eglot.** Install the two servers, then open a file in its tree-sitter or
language mode:

```sh
uv tool install basedpyright
npm install -g typescript-language-server typescript@6
```

```text
M-x eglot
M-x eglot-show-call-hierarchy        (C-u first, to choose the direction)
```

Pass if a cross-file caller appears in both languages and the jump is correct.
The `@6` pin is a precaution: whether typescript-language-server works with
TypeScript 7 is *unconfirmed*.

**2. Callmap.** Needs Neovim 0.11+ and the servers from trial 1. The settings
file below is untested, and based on
[Neovim's LSP docs](https://github.com/neovim/neovim/blob/release-0.11/runtime/doc/lsp.txt):

```sh
git clone https://github.com/TylerIllman/Callmap /var/tmp/callmap
cat > /var/tmp/callmap.lua <<'LUA'
vim.opt.rtp:prepend('/var/tmp/callmap')
vim.lsp.config('py', { cmd = { 'basedpyright-langserver', '--stdio' },
  filetypes = { 'python' }, root_markers = { 'pyproject.toml', '.git' } })
vim.lsp.config('ts', { cmd = { 'typescript-language-server', '--stdio' },
  filetypes = { 'typescript', 'typescriptreact' }, root_markers = { 'tsconfig.json', '.git' } })
vim.lsp.enable({ 'py', 'ts' })
require('callmap').setup({})
LUA
tmux display-popup -d "$PWD" -w 90% -h 90% -E 'nvim -u /var/tmp/callmap.lua path/to/file.py'
```

Put the cursor on a function and run `:Callmap`. Pass if the layout answers
"what happens here" faster than reading the file.

**3. graph-it.** Writes a self-ignoring `.graph-it/` cache in the Worktree:

```sh
export GRAPH_IT_DISABLE_UPDATE_CHECK=1 GRAPH_IT_NO_STATS=1
npx @magic5644/graph-it-live
```

```text
/callers path/to/file.py#function_name --depth=2
/check-dependencies path/to/Component.tsx
/review-pr --base main
```

Pass if text lists with an action menu are good enough to skip building.

**4. srcly.**

```sh
uvx srcly path/to/worktree
uvx srcly compare main
```

Open Graph, then Symbols, on the same function. Pass if keeping a browser tab
beside tmux is acceptable.

**5. flowsegul.** Ask the author for a licence before any lasting use. Its
installer only adds a symlink, so it can be skipped:

```sh
git clone https://github.com/hackertehlike/flowsegul /var/tmp/flowsegul
/var/tmp/flowsegul/scripts/flowsegul --changed
/var/tmp/flowsegul/scripts/flowsegul serve
```

Pass if known frontend requests reach the right handlers.

**Import paths**, which decide whether need 2 is already met by two commands:

```sh
uv run --with grimp python -c \
  "import grimp; print(grimp.build_graph('pkg').find_shortest_chain('pkg.a', 'pkg.b'))"
npx fallow trace --path src/App.tsx src/api/client.ts
```

## Open questions

1. **Does a map like this help on real questions?** #910 tests that.
2. **How well does call hierarchy hold up on a real frontend?** It follows JSX in
   a small sample, but not callbacks passed as props.
3. **Does TypeScript 7's call hierarchy work as well?** Projects on 5.9 or 6.0 can
   use typescript-language-server; those on 7 have `tsc --lsp`, untested here.
4. **What is the app in the screenshot?** Where the image was found would settle it.

Callmap, viz, srcly and flowsegul each have six stars or fewer, and none is known
to have been audited. Read their source before running them on private code.
