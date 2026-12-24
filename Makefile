# Developer tasks. Uses uv (https://docs.astral.sh/uv/) for the virtualenv
# and installs; everything runs inside .venv.
#
#   make install        create .venv and install the package + dev deps
#   make linux-gui      add the Qt toolkit pywebview needs to open a window on Linux
#   make test           run the full test suite
#   make test T=tests.test_proofreading   run one module / class / test
#   make run            launch the app

VENV           := .venv
PY             := $(VENV)/bin/python
T              ?=

.DEFAULT_GOAL := help
.PHONY: help venv install linux-gui test pytest run self-test zizmor walk modules corpus corpus-push corpus-pull corpus-status corpus-push-public corpus-push-private corpus-pull-public corpus-pull-private tf-services tf-state-bucket tf-init tf-validate tf-plan tf-apply winvm-start winvm-password winvm-connect winvm-stop winvm-fresh worker-help set-version wheel clean

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*## ' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*## "}; {printf "  \033[36m%-15s\033[0m %s\n", $$1, $$2}'

$(PY):
	uv venv $(VENV)

venv: $(PY) ## Create the virtualenv (.venv)

# The versions come from uv.lock. After a change to the dependencies in
# pyproject.toml, run `uv lock`. --inexact keeps what other extras installed.
install: $(PY) ## Install the package (editable) with dev dependencies
	uv sync --locked --inexact --extra dev

linux-gui: $(PY) ## Add the Qt toolkit pywebview needs for `make run` on Linux
	uv sync --locked --inexact --extra linux-gui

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

# The token is for the checks that ask GitHub, such as known vulnerabilities.
# Without a signed-in gh, zizmor skips those and runs the rest. The version is
# fixed, because zizmor is given that token: keep it the one that the
# zizmor-action in ci.yml runs (its log names it).
zizmor: ## Check the GitHub Actions workflows (CI runs this too; checks more when gh is signed in)
	@GH_TOKEN="$$(gh auth token)" && export GH_TOKEN || { unset GH_TOKEN; echo "No GitHub token: skipping the checks that ask GitHub"; }; \
	  uvx zizmor@1.33.1 --pedantic --strict-collection .

walk: $(PY) ## Walk through the real page in a hidden window, in a temporary study (after a change to how the page and Python talk)
	PYTHONPATH=src $(PY) tools/walk.py

modules: $(PY) ## Draw the graph of the modules and their imports, and open it in the browser
	$(PY) tools/module_graph.py

corpus: $(PY) ## Test corpus of real recordings (A="list" | "transcribe" | "run" | "accept" | "metrics" | ...)
	PYTHONPATH=src $(PY) tools/corpus.py $(or $(A),list)

# Recordings are in no repository: they are too big. Those of the public
# cases are in a Google Cloud Storage bucket that anyone can read. The private
# cases are whole in another bucket, which only the people who work on them
# can read. The targets below need gcloud. None of them deletes anything, and
# of two copies of a file the newer one stays.
CORPUS_PUBLIC_BUCKET  := gs://al-alumenans-corpus-public
CORPUS_PRIVATE_BUCKET := gs://al-alumenans-corpus
CORPUS_PUBLIC  := tests/corpus/public
CORPUS_PRIVATE := tests/corpus/private
CORPUS_RSYNC   := gcloud storage rsync --skip-if-dest-has-newer-mtime
# What is left out of a copy: of a private case its scratch output, of a
# public case everything but the recording.
CORPUS_WHOLE   := --exclude='(^|/)out/|\.DS_Store$$'
CORPUS_AUDIO   := --exclude='^(?!.*\.(m4a|mp3|wav|ogg|mp4)$$)'
# A private target begins with this check. Without access to the private
# bucket, the target says so and does nothing.
CORPUS_PRIVATE_ACCESS := gcloud storage ls $(CORPUS_PRIVATE_BUCKET) >/dev/null 2>&1 || \
	{ echo "The private cases are skipped: gcloud cannot read $(CORPUS_PRIVATE_BUCKET)."; exit 0; }

corpus-push: corpus-push-public corpus-push-private ## Copy the public recordings, and the private cases, to their buckets

corpus-pull: corpus-pull-public corpus-pull-private ## Copy the public recordings, and the private cases, from their buckets

# A dry run of both directions. For each file that a push or a pull would
# copy, gcloud prints "Would copy <source> to <destination>". If the dry run
# fails, its output is shown and nothing is concluded from it.
corpus-status: ## Show which corpus files a push or a pull would copy, and what to run
	@for way in push pull; do \
		output=$$($(MAKE) -s corpus-$$way CORPUS_RSYNC='$(CORPUS_RSYNC) --dry-run' 2>&1) || \
			{ echo "$$output"; echo "The dry run of the $$way failed, so nothing is known about it."; exit 1; }; \
		echo "$$output" | grep '^The private cases are skipped'; \
		files=$$(echo "$$output" | sed -n -e 's/^Would copy \(.*\) to [a-z]*:\/\/.*/  \1/p' | sed -e 's/file:\/\///' -e 's/#[0-9]*$$//'); \
		if [ -n "$$files" ]; then \
			echo "A $$way would copy these files:"; echo "$$files"; \
			printf '\033[33mRun: make corpus-%s\033[0m\n' $$way; \
		else \
			echo "A $$way would copy nothing."; \
		fi; \
	done

corpus-push-public:
	@for manifest in $(wildcard $(CORPUS_PUBLIC)/*/case.toml); do \
		name=$$(basename $$(dirname $$manifest)); \
		$(CORPUS_RSYNC) $(CORPUS_AUDIO) --recursive $(CORPUS_PUBLIC)/$$name $(CORPUS_PUBLIC_BUCKET)/$$name || exit 1; \
	done

corpus-push-private:
	@$(CORPUS_PRIVATE_ACCESS); \
	[ -d $(CORPUS_PRIVATE) ] || exit 0; \
	for manifest in $(wildcard $(CORPUS_PRIVATE)/*/case.toml); do \
		name=$$(basename $$(dirname $$manifest)); \
		$(CORPUS_RSYNC) $(CORPUS_WHOLE) --recursive $(CORPUS_PRIVATE)/$$name $(CORPUS_PRIVATE_BUCKET)/$$name || exit 1; \
	done; \
	$(CORPUS_RSYNC) $(CORPUS_WHOLE) $(CORPUS_PRIVATE) $(CORPUS_PRIVATE_BUCKET)

corpus-pull-public:
	@$(CORPUS_RSYNC) --recursive $(CORPUS_PUBLIC_BUCKET) $(CORPUS_PUBLIC)

corpus-pull-private:
	@$(CORPUS_PRIVATE_ACCESS); \
	mkdir -p $(CORPUS_PRIVATE); \
	$(CORPUS_RSYNC) $(CORPUS_WHOLE) --recursive $(CORPUS_PRIVATE_BUCKET) $(CORPUS_PRIVATE)

# The team's infrastructure in Google Cloud, which infra/ describes and
# infra/README.md explains: a Windows machine for testing the app over remote
# desktop, and the public bucket that CI publishes each build to.
GCP_PROJECT      := al-alumenans
GCP_REGION       := us-west1
WINVM            := alumenans-windows
WINVM_ZONE       := $(GCP_REGION)-b
DEVELOPERS_GROUP := alumenans-devs@arendtlabs.org
GITHUB_REPO      := hannah-arendt/alumenans
TF_STATE_BUCKET  := $(GCP_PROJECT)-tfstate
TF               := terraform -chdir=infra
TF_ARGS          := -var project_id=$(GCP_PROJECT) -var region=$(GCP_REGION) -var zone=$(WINVM_ZONE) -var vm_name=$(WINVM) \
                    -var developers_group=$(DEVELOPERS_GROUP) -var github_repository=$(GITHUB_REPO) \
                    -var corpus_public_bucket=$(CORPUS_PUBLIC_BUCKET:gs://%=%) -var corpus_private_bucket=$(CORPUS_PRIVATE_BUCKET:gs://%=%)
WINVM_GCLOUD     := --project=$(GCP_PROJECT) --zone=$(WINVM_ZONE)

tf-services: ## Once per project: enable the Google Cloud APIs that infra/ needs
	gcloud services enable --project=$(GCP_PROJECT) \
		cloudresourcemanager.googleapis.com compute.googleapis.com iam.googleapis.com \
		iamcredentials.googleapis.com iap.googleapis.com sts.googleapis.com

# Terraform needs this bucket before its first init, so Terraform cannot
# create it. Versioning keeps earlier states recoverable.
tf-state-bucket: ## Once per project: create the bucket that keeps Terraform's state
	gcloud storage buckets describe gs://$(TF_STATE_BUCKET) >/dev/null 2>&1 || \
	  gcloud storage buckets create gs://$(TF_STATE_BUCKET) --project=$(GCP_PROJECT) --location=$(GCP_REGION) \
	    --uniform-bucket-level-access --public-access-prevention
	gcloud storage buckets update gs://$(TF_STATE_BUCKET) --versioning

tf-init:
	$(TF) init -input=false -reconfigure -backend-config="bucket=$(TF_STATE_BUCKET)"

tf-validate: ## Check the format and the consistency of infra/ (needs no credentials)
	$(TF) fmt -check -recursive
	$(TF) init -backend=false -input=false
	$(TF) validate

tf-plan: tf-init ## Show what tf-apply would change in Google Cloud
	$(TF) plan $(TF_ARGS)

tf-apply: tf-init ## Make Google Cloud match infra/ (Terraform shows the changes and asks first)
	$(TF) apply $(TF_ARGS)

winvm-start:
	gcloud compute instances start $(WINVM) $(WINVM_GCLOUD)

# Windows needs about a minute after the start before it answers, and gcloud
# gives up after 30 seconds on a password and at once on a tunnel. So both
# commands below are tried again until they succeed. The trap ends the loop on
# Ctrl-C. --quiet keeps gcloud from asking for confirmation at every attempt.
winvm-password: winvm-start ## Create your account on the Windows test machine, or reset its password
	@trap 'exit 0' INT; \
	until gcloud compute reset-windows-password $(WINVM) $(WINVM_GCLOUD) --quiet; do \
		echo "Windows is not ready yet. Trying again in 10 seconds (Ctrl-C gives up)."; sleep 10; \
	done

winvm-connect: winvm-start ## Start the Windows test machine and open the tunnel for remote desktop on localhost:3389
	@trap 'exit 0' INT; \
	until gcloud compute start-iap-tunnel $(WINVM) 3389 --local-host-port=localhost:3389 $(WINVM_GCLOUD); do \
		echo "Windows does not accept connections yet. Trying again in 10 seconds (Ctrl-C gives up)."; sleep 10; \
	done

winvm-stop: ## Stop the Windows test machine (a stopped machine costs only its disk)
	gcloud compute instances stop $(WINVM) $(WINVM_GCLOUD)

winvm-fresh: tf-init ## Replace the Windows test machine with a new one (its accounts and files are lost)
	$(TF) apply $(TF_ARGS) -replace=google_compute_instance.windows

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
