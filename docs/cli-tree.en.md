# CLI Capability Map

This page is the compact capability map for the `ChatBili` CLI. Use it to review which commands are first-class entries and which are still boundary or planned slots. After scaffolding, update it with the real command tree; do not present unimplemented commands as available operations.

Importable Python functions are mapped in [Interface Tree](interface-tree.md). Current package boundaries are tracked in [Capability Map](capability-map.md).

## Top-Level Commands

```text
chatbili
├── --help                     # Show CLI help and registered commands
├── --version                  # Print the current package version
├── --tree                     # Print the registered CLI tree with parameter signatures
├── --tree-brief               # Keep command nodes and descriptions, but omit signatures
└── download [TARGET]          # Download a video by BV id, av id, or link
```

## Base Entries

```text
chatbili --help           # Verify the command is installed and inspect the current command tree
chatbili --version        # Verify the installed version
chatbili --tree           # Read back the CLI contract with parameter signatures
chatbili --tree-brief     # Read back the brief CLI contract without parameter signatures
```

`--help`, `--version`, `--tree`, and `--tree-brief` are the scaffolded verification entries. The top-level CLI registers both tree flags through ChatStyle's shared `add_tree_option()`. `--tree` shows command parameter signatures and `--tree-brief` keeps their nodes and descriptions while omitting those signatures.

## Download Videos

```bash
chatbili download BV17x411w7KC              # All parts, into the current directory
chatbili download BV17x411w7KC -p 2 -q 720  # Part 2 only, 720p at most
chatbili download BV17x411w7KC --audio-only # Audio only
chatbili download BV17x411w7KC --danmaku    # Also save danmaku XML
```

An av id, a video URL (`?p=N` selects that part), or a b23.tv short link also works; `-o` sets the output directory. File paths go to stdout and progress goes to stderr.

Bilibili offers only lower resolutions without a login. Use `--cookies-from-browser chrome` to read the login of a local browser; ChatBili neither stores nor prints cookies. Download only content you are entitled to use.

## Status Contract

| Status | Meaning |
| --- | --- |
| Implemented | Command, function, and tests exist |
| Verified | Covered by CI, local smoke, or real-service practice |
| Planned / checkpoint | Keep only boundary notes; do not write operation tutorials before implementation |

## Implementation Contract

- Every implemented command must map back to a Python function, class, or service layer.
- If a command writes remote state, document credentials, permissions, dry-run/checkpoint behavior, or confirmation boundaries.
- When adding a command, update README, the interface tree, capability map, tests, and related flow pages together.
