PYTHON ?= python3

.PHONY: test

test:
	$(PYTHON) scripts/package_install_smoke.py
