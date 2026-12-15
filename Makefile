.PHONY: check check-core test test-verbose validate lint smoke validate-swayshell

SWAYSHELLCTL ?= swayshellctl

check: validate test lint smoke

# Núcleo sin escritorio: sin lint QML ni smoke Wayland (validate se omite si no hay omarchy).
check-core: validate test

validate:
	@if command -v omarchy >/dev/null 2>&1; then omarchy plugin validate .; \
	else echo "omarchy no disponible: validate omitido (el validador es de Omarchy)"; fi

test:
	python3 -m unittest discover -s tests -q

test-verbose:
	python3 -m unittest discover -s tests -v

lint:
	python3 tools/lint-qml.py

smoke:
	python3 tools/preview.py --smoke --live

validate-swayshell:
	@test -n "$(SWAYSHELL_SHELL)" || { echo "Error: SWAYSHELL_SHELL is required (path to swayshell/shell)" >&2; exit 1; }
	@set -e; \
	tmp=$$(mktemp -d); \
	trap 'rm -rf "$$tmp"' EXIT; \
	dir="$$tmp/ai-team"; \
	python3 tools/swayshell_module.py build --out "$$dir"; \
	"$(SWAYSHELLCTL)" module validate "$$dir"; \
	python3 tools/lint-qml.py --root "$$dir" --import-path "$(SWAYSHELL_SHELL)"
