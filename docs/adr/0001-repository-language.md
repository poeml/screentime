# 0001 — Repository language is English

> Historical decision record; not current operating instructions. Current note: technical documentation remains English where possible; German and English end-user guides and README are now provided. The current German DESIGN is intentional.
> [Current design](../../DESIGN.md) · [Documentation index](../README.md)

- Status: accepted
- Date: 2026-12-06

## Context

The project is being started by a German-speaking author, on German systems,
for a household whose users speak German. `DESIGN.md` was written in German.
The intent is to publish on GitHub and to let the project grow beyond one
maintainer, possibly into Debian.

## Decision

Code, commit messages, package descriptions, man pages and documentation in
this repository are written in English. `DESIGN.md` stays German for now and
is translated when the design settles; until then it is the single German
document in the tree.

User-facing strings are not covered by this decision. They belong in the
program's translation catalogue, with German as the first translation, so
that a child sees German and a future contributor sees English.

## Consequences

- A tester who is not a German speaker can work through `docs/testplan-0.1.md`
  unassisted. That matters because the Gate 0.1 results are the project's
  go/no-go signal, and the person best placed to reproduce them may not be the
  author.
- The design document and the code drift apart in language until `DESIGN.md`
  is translated. Terms from the spec (`lease`, `grant`, `revoke`, `fence`)
  are used verbatim in code and docs to keep the mapping obvious.
- German remains available for conversation, review notes, and the
  translation catalogue.
