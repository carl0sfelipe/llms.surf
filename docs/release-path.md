# From dev to the public version

| Branch | Who writes | What it is |
|---|---|---|
| `dev` | agents | everything already built, joined and tested together |
| `test` | agents, one cut at a time | what waits for the owner to look and say yes |
| `main` | the owner only | the public version |
| `gh-pages` | published by hand, from `main` | the site at llms.surf |

1. Work lands on `dev`. CI runs every suite on each push.
2. A cut goes to `test` when it is ready to be seen. It may be smaller than `dev`.
3. The owner looks at it, then merges the pull request `test` -> `main`. Nobody else merges it, and no
   agent pushes to `main`.
4. The site is published from `main`, with the owner's yes for that publication.

`.github/workflows/release-path.yml` refuses a pull request into `main` from any other branch. It
cannot stop a direct push: for that, turn on a branch rule for `main` that requires a pull request
and the `release-path` check.
