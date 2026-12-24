# Contributing

See [docs.unstract.com](https://docs.unstract.com/unstract/contributing/unstract).

## PR titles, labels and release branches

Every change merges to `main` first, except a release-only change (see
`release-branch-only` below). Release lines are `release/X.Y` branches, and
the Backport workflow copies fixes from `main` to the lines that need them. The PR
labels decide what it copies, so set them when you open the PR.

- **Title:** `TICKET [TYPE] text`, or `[TYPE] text` with no ticket. The `lint-pr`
  check fails on any other form, whatever the labels. The type feeds the changelog and
  says whether a label is required; only the label decides what Backport copies.
- **A `[FIX]`, `[HOT-FIX]` or `[MISC]` PR into `main` needs exactly one routing label.**
  `lint-pr` fails without one. Other types stay on `main` without one, unless a label
  routes them:
  - **`patch/X.Y`** (for example `patch/0.188`): Backport also copies it to
    `release/X.Y` and to every newer active line. Name the oldest line that needs the
    fix. Backport copies it to each of those lines after the merge, released lines
    included. `backport/X.Y` is the same label.
    A line released for cloud whose on-prem is still in RC counts as released: if only
    its on-prem RC needs the fix, label it `patch/X.Y` for that line.
  - **`security-update`:** rare, not for every security fix: only when you
    explicitly want the fix on every active line. Read as
    `patch/<oldest active line>`; Auto RC then takes an on-prem RC on each
    released line. Never with a line label.
  - **`main-only`:** it stays on `main`. Never with a line label.
  - **A revert** takes the routing label of the PR it reverts. GitHub's Revert
    button opens it with no label.
  - **Choose by whether a release line needs the change:** a `[FIX]` can be
    `main-only`, and a `[MISC]` can need a backport. If unsure, ask whoever raised the
    PR. Never add a routing label by automation.
- **A PR into `release/X.Y`** needs no routing label, and `lint-pr` refuses `main-only`
  and `security-update` there.
- **`release-branch-only`:** only for a PR into `release/X.Y` with a change that is not
  on `main`. Add it when you open the PR. `lint-pr` refuses it on a PR into `main`.
