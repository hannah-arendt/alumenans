# Developer tasks. Uses uv (https://docs.astral.sh/uv/) for the virtualenv
# and installs; everything runs inside .venv.
#
#   make install        create .venv and install the package + dev deps
#   make linux-gui      add the Qt toolkit pywebview needs to open a window on Linux
#   make test           run the full test suite
#   make test T=tests.test_proofreading   run one module / class / test
#   make run            launch the app

PYTHON_VERSION ?= 3.13
VENV           := .venv
PY             := $(VENV)/bin/python
T              ?=

.DEFAULT_GOAL := help
.PHONY: help venv install linux-gui test pytest run self-test walk modules corpus corpus-push corpus-pull corpus-push-public corpus-push-private corpus-pull-public corpus-pull-private worker-help set-version wheel clean

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*## ' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*## "}; {printf "  \033[36m%-15s\033[0m %s\n", $$1, $$2}'

$(PY):
	uv venv --python $(PYTHON_VERSION) $(VENV)

venv: $(PY) ## Create the virtualenv (.venv)

install: $(PY) ## Install the package (editable) with dev dependencies
	uv pip install --python $(PY) -e '.[dev]'

linux-gui: $(PY) ## Add the Qt toolkit pywebview needs for `make run` on Linux
	uv pip install --python $(PY) -e '.[linux-gui]'

test: $(PY) ## Run tests with unittest (T=tests.test_x[.Class[.test]] for a subset)
ifeq ($(strip $(T)),)
	PYTHONPATH=src $(PY) -m unittest discover -s tests
else
	PYTHONPATH=src $(PY) -m unittest $(T)
endif

pytest: $(PY) ## Run tests with pytest
	$(PY) -m pytest

run: $(PY) ## Launch the app
	$(PY) -m alumenans

self-test: $(PY) ## Check the install works, without a window or models (what CI runs)
	PYTHONPATH=src $(PY) -m alumenans --self-test

walk: $(PY) ## Walk through the real page in a hidden window, in a temporary study (after a change to how the page and Python talk)
	PYTHONPATH=src $(PY) tools/walk.py

modules: $(PY) ## Draw the graph of the modules and their imports, and open it in the browser
	$(PY) tools/module_graph.py

corpus: $(PY) ## Test corpus of real recordings (A="list" | "transcribe" | "run" | "accept" | "metrics" | ...)
	PYTHONPATH=src $(PY) tools/corpus.py $(or $(A),list)

# Recordings are in no repository: they are too big. Those of the public
# cases are in a Google Cloud Storage bucket that anyone can read. The private
# cases are whole in another bucket, which whoever keeps them names in
# ALUMENANS_CORPUS_BUCKET (gs://name, no trailing slash); without it the
# private part is left alone. The two targets below need gcloud. Neither
# deletes anything, and of two copies of a file the newer one stays.
CORPUS_PUBLIC_BUCKET := gs://al-alumenans-corpus-public
CORPUS_PUBLIC  := tests/corpus/public
CORPUS_PRIVATE := tests/corpus/private
CORPUS_RSYNC   := gcloud storage rsync --skip-if-dest-has-newer-mtime
# What is left out of a copy: of a private case its scratch output, of a
# public case everything but the recording.
CORPUS_WHOLE   := --exclude='(^|/)out/|\.DS_Store$$'
CORPUS_AUDIO   := --exclude='^(?!.*\.(m4a|mp3|wav|ogg|mp4)$$)'
CORPUS_BUCKETS := public $(if $(ALUMENANS_CORPUS_BUCKET),private)

corpus-push: $(CORPUS_BUCKETS:%=corpus-push-%) ## Copy the public recordings, and the private cases, to their buckets

corpus-pull: $(CORPUS_BUCKETS:%=corpus-pull-%) ## Copy the public recordings, and the private cases, from their buckets

corpus-push-public:
	@for manifest in $(wildcard $(CORPUS_PUBLIC)/*/case.toml); do \
		name=$$(basename $$(dirname $$manifest)); \
		$(CORPUS_RSYNC) $(CORPUS_AUDIO) --recursive $(CORPUS_PUBLIC)/$$name $(CORPUS_PUBLIC_BUCKET)/$$name || exit 1; \
	done

corpus-push-private:
	@for manifest in $(wildcard $(CORPUS_PRIVATE)/*/case.toml); do \
		name=$$(basename $$(dirname $$manifest)); \
		$(CORPUS_RSYNC) $(CORPUS_WHOLE) --recursive $(CORPUS_PRIVATE)/$$name $(ALUMENANS_CORPUS_BUCKET)/$$name || exit 1; \
	done
	@$(CORPUS_RSYNC) $(CORPUS_WHOLE) $(CORPUS_PRIVATE) $(ALUMENANS_CORPUS_BUCKET)

corpus-pull-public:
	@$(CORPUS_RSYNC) --recursive $(CORPUS_PUBLIC_BUCKET) $(CORPUS_PUBLIC)

corpus-pull-private:
	@mkdir -p $(CORPUS_PRIVATE)
	@$(CORPUS_RSYNC) $(CORPUS_WHOLE) --recursive $(ALUMENANS_CORPUS_BUCKET) $(CORPUS_PRIVATE)

worker-help: $(PY) ## Show the transcription worker's command-line options
	$(PY) -m alumenans.transcription.worker --help

set-version: ## Set the app version everywhere (V=x.y.z); releases pick one themselves
	@test -n "$(V)" || { echo "Usage: make set-version V=x.y.z"; exit 1; }
	python3 tools/version.py set $(V)

wheel: ## Build a wheel into dist/
	uv build --wheel -o dist .

clean: ## Remove build artifacts and caches (keeps .venv)
	rm -rf build dist src/*.egg-info .pytest_cache
	find . -path ./$(VENV) -prune -o -name __pycache__ -type d -prune -exec rm -rf {} +
