.PHONY: help check test verify

help:
	@echo 'make check   Parse shell scripts, build the Rust client and compile Python sources'
	@echo 'make test    Run the offscreen test suite using .venv'

	@echo 'make verify  Run check and the full suite, then list manual checks'

verify: check test
	@echo 'Skipped integrations are unverified. Wayland focus, shortcuts and Orca still need desktop checks: docs/runbooks/regression.md'

check:
	@status=0; for script in install.sh uninstall.sh bin/quickview packaging/*.sh packaging/*/*.sh; do \
		bash -n "$$script" || { echo "::error file=$$script::bash -n failed"; status=1; }; \
	done; exit "$$status"
	@set -e; tmp=$$(mktemp -d); trap 'rm -rf "$$tmp"' EXIT; \
		rustc -O -C strip=symbols -C panic=abort --edition 2021 -o "$$tmp/quickview-client" src/native/client.rs; \
		PYTHONPYCACHEPREFIX="$$tmp/cache" python3 -m compileall -q -x '/node_modules/' src scripts tests

test:
	.venv/bin/python -m unittest discover -v -s tests -t .
