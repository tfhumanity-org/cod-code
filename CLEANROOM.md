# Clean-room process

This repo publishes **behavioural specifications** and an **independent reimplementation**. It does not publish Anthropic's code or prompt text. This file records what each participant saw.

```
Shipped binaries ──(local extraction, never committed)──► analysis notes (private, not in this repo)
                                                               │
                                       DIRTY SIDE: spec writers read the notes
                                                               ▼
                                                  spec/  (paraphrased behaviour, data shapes,
                                                          constants, own pseudocode; no quotes,
                                                          no identifiers, no offsets)
                                                               │
                                       ═══════ wall: only spec/ crosses ═══════
                                                               ▼
                                       CLEAN SIDE: implementers given ONLY spec/
                                                               ▼
                                                  cleanroom/  (original Python + pseudocode)
```

## Participants and what they saw

| Stage | Participant | Saw | Did not see | Produced |
|---|---|---|---|---|
| Extraction & analysis | analysis agents (Oct 2026) | locally extracted CLI 2.1.295 / desktop 2.31226.1 bundles; refreshed against CLI 2.1.299 → 2.1.304 / desktop 3.1623.0 on 21 Oct 2026, and CLI 2.1.308 → 2.1.309 / desktop 4.29.0 on 28 Oct 2026 | n/a | private analysis notes |
| Spec | 4 spec-writer agents | private analysis notes | extracted bundles | `spec/` |
| Clean implementation | 1 architect + 5 parallel implementers + 1 integrator, each a fresh agent restricted to a workspace containing only `spec/` | `spec/`, each other's `cleanroom/` code | analysis notes, extracted bundles, binaries | `cleanroom/` (harnesslab, ~33k lines incl. tests, 787 tests; updated to the 2.1.304 spec revision by a fresh clean-side implementer, 855 tests; then to the 2.1.309 revision, 891 tests) |
| Similarity audit | repo maintainer (dirty side) | everything | n/a | an automated 8-word-sequence comparison of `spec/` and `cleanroom/` against the original bundles; flagged prose (file plus the short matched word sequence, 9 sequences in total) was handed to a clean-side editor, who reworded those sentences |
| Publication | repo maintainer | everything | n/a | copied `cleanroom/` in unmodified |

The December 2026 Desktop refresh used static analysis of build 18.35363.0. The same maintainer inspected the extracted bundle, recorded private evidence and wrote the paraphrased updates to specs 00 and 08. The Python implementation was outside this refresh.

## Rules the spec obeys
- No verbatim prompt, tool-description, error-message or code text from the original.
- Prompts are described by purpose and required content, never restated.
- No minified identifiers, internal function or class names, file offsets, telemetry event names, feature-flag IDs, internal codenames, internal URLs, or unreleased-product details.
- Interface-level facts *are* kept because they're needed for compatibility: public tool names and fields, hook events, settings keys, env vars, file formats, and numeric thresholds.
- Algorithms are written as the spec writers' own pseudocode.

## Verification
- **Identifier scan.** `spec/` contains none of the banned identifier classes: internal event or flag names, codenames, minified names, offsets.
- **8-gram overlap scan** against the original bundles.
  - Remaining matches in `spec/` and `cleanroom/` are interface facts needed for compatibility: JSON schemas and field names, API wire formats, enum values, env var names, settings-source names, command and bundle-ID lists, regex character classes.
  - Prose matches were reworded by a clean-side editor.

## Honest limits
- **Procedural, not physical.** "Clean" here means the implementers ran in a fresh context with access only to a workspace containing `spec/`, plus instructions not to look elsewhere. It wasn't a separate legal team on separate machines.
- **Copyright only.** A clean room is a defence against copyright claims on the implementation. It doesn't override terms of service, and it doesn't address trade secrets.
- **Not legal advice.** If you plan to rely on this commercially, get your own advice.
- **Unofficial.** Not affiliated with or endorsed by Anthropic. "Claude" and "Claude Code" are Anthropic trademarks, used here only to identify what was studied.
