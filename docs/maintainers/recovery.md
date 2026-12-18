# Recover QuickView

Use a private, encrypted destination outside the checkout. Close editors and
pause builds first. GitHub cannot restore unpublished commits or local files.
Run these commands from the repository root in Bash with GNU tar.

## Back Up

Set BACKUP_ROOT to the mounted private destination. Check the untracked list
before copying. Stop if it contains anything you cannot store there. Ignored
files, including installed dependencies, are excluded. Review any irreplaceable
ignored work separately.

```bash
set -euo pipefail
umask 077
backup=$(mktemp -d "${BACKUP_ROOT:?}/quickview.XXXXXXXX")
echo "$backup"
git status --short --untracked-files=all
git rev-parse HEAD > "$backup/head"
git bundle create "$backup/history.bundle" --all
git bundle verify "$backup/history.bundle"
git diff --binary --cached HEAD > "$backup/index.patch"
git diff --binary > "$backup/work.patch"
git ls-files --others --exclude-standard -z > "$backup/new.paths"
```

After reviewing the paths, finish the backup in the same shell.

```bash
tar -cf "$backup/new.tar" --null -T "$backup/new.paths"
(cd "$backup" && sha256sum head history.bundle index.patch work.patch new.paths new.tar > SHA256SUMS)
```

Store a private export of repository settings and rules alongside the bundle
before changing GitHub. Include repository identity and rule IDs. Never include
tokens. Keep account recovery codes in a separate secure location.

## Rehearse the Restore

Use a fresh directory. Keep the original checkout and backup untouched.

```bash
(cd "$backup" && sha256sum -c SHA256SUMS)
restore=$(mktemp -d)
git clone "$backup/history.bundle" "$restore/quickview"
cd "$restore/quickview"
git switch -c recovered "$(cat "$backup/head")"
if test -s "$backup/index.patch"; then git apply --index "$backup/index.patch"; fi
if test -s "$backup/work.patch"; then git apply "$backup/work.patch"; fi
tar --same-permissions --keep-old-files -xf "$backup/new.tar"
git diff --cached --binary HEAD | cmp - "$backup/index.patch"
git diff --binary | cmp - "$backup/work.patch"
tar --compare -f "$backup/new.tar"
git status --short --untracked-files=all
```

Compare the recovered paths and refs with the source. Rebuild the test
environment inside the restored tree and follow [Regression Checks](../runbooks/regression.md).
Confirm the preview imports and open a sample before relying on this copy.
The clone points at a local bundle. Verify ownership and the intended remote
before reconnecting. If GitHub access is lost, recover the owner account first,
then compare live settings with the saved export. Restore only reviewed changes.
