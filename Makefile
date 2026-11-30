# Objetivos de la versión final. Los que no son de este repositorio se delegan en ../uafeg/Makefile.
#   make test        tests de este repositorio
#   make reproduce   tablas, figuras e informe desde los artefactos (sin reentrenar)
#   make demo        demo web local
#   make hitl        análisis de la revisión humana
SHELL := /bin/bash
PY := env -u PYTHONPATH "$(CURDIR)/.venv/bin/python"
.PHONY: test reproduce demo hitl hitl-app
test:
	$(PY) -m pytest -q -p no:cacheprovider
reproduce demo hitl hitl-app:
	$(MAKE) -C ../uafeg $@
