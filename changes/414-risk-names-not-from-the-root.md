patch
The risk screen compares a file that an issue's `Files:` line does not name from the repository's root (#414).
With `build.sensitive_paths` set, `Files: src/a.ts, mw.ts`, `.../mw.ts`, `../src/mw.ts` and `@/src/mw.ts` met no
root entry such as `/src/mw.ts` and still counted as clear paths, so a plan went on without a council and without
its wording being read. Now a name without any folder counts when an entry with a folder ends in that name, and a
name with a folder `..`, `...` or `@` in it is compared by what follows that folder and leaves the naming
unclear, so the wording is read as well. A name with `+` or `-` in front is compared with and without the sign.
A note in brackets is read for `(+src/mw.ts)`, `(src/mw.ts.)`, a bracketed name, a glob, braces and a word such
as `Dockerfile`. The lane's words for an open decision also include "to be determined" and "to be defined". `docs/build-system.md` names what is still not compared. Nothing that was held by its
path before is let through now; some lines are held that were not, among them a root file that shares its name
with a listed file (`index.ts` with the entry `src/*.ts`; `./index.ts` says the root and stays clear).
