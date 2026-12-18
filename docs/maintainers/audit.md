# Audit Notes

Maintainer notes from the December 2026 release audit.

## Audit Base

The December 2026 audit started from the working tree at `5055a6d`, including local and untracked files. The earlier feature review began at `95e029f`. To refresh the dependency groups in [Regression Checks](../runbooks/regression.md), search Python sources for each module named there (for example `rg -n 'from qv.preview import session' --type py`) and shell scripts for `src/qv/desktop/integrations.py`. Follow each caller through to its tests and include new consumers in the affected group.
