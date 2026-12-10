.PHONY: help bootstrap worktree lock lock-check lock-gate deps typeset-env probe smoke run shot shot-xvfb test test-serial lint format format-file typecheck typecheck-all verify check clean

PY  := .venv/bin/python
PIP := .venv/bin/python -m pip

# xvfb-run needs an explicit screen: its default is 8-bit, and GLX will not give
# out an OpenGL 3.3 core context on an 8-bit visual. That failure surfaces as a
# context-creation error that reads like a driver bug.
XVFB_RUN ?= xvfb-run -a --server-args=-screen 0 1600x1000x24

ifeq ($(strip $(DISPLAY)),)
HEADLESS ?= 1
else
HEADLESS ?= 0
endif

ifeq ($(HEADLESS),1)
GUI := $(XVFB_RUN)
else
GUI :=
endif

# Where a recipe here finds the imtypeset library imscribe draws through: tests, the
# app, the window targets. The rule is pptmstr's own (pptmstr/pairing.py), and the
# first line that applies:
#
#   IMTYPESET_LIBRARY or IMTYPESET_PYTHON     in the environment or on the command
#   is set by the caller                      line, empty or not: nothing is added,
#                                             so a library named from outside never
#                                             meets this checkout's package. AN
#                                             INSTALLED imtypeset READS NEITHER, so
#                                             beside one they choose nothing and
#                                             `IMTYPESET_LIBRARY=` does not run
#                                             without the library: a warning says so.
#   IMSCRIBE_NO_TYPESET=1                     no library, and the one way to say so:
#                                             `make test IMSCRIBE_NO_TYPESET=1`. It is
#                                             imscribe's own switch, so it means the
#                                             same to a bare pytest and to pptmstr.
#   an imtypeset distribution is installed    nothing is exported: imscribe imports it
#                                             and it finds the library it carries.
#                                             What installing pptmstr's requirements
#                                             leaves, and the normal route.
#   otherwise, the pair `make deps` builds    both variables are exported if
#                                             `typeset_deps.py pair` answers ok: the
#                                             pair is whole and was built from the
#                                             commit imtypeset.ref names. Always as
#                                             a pair, because a library with another
#                                             build's package fails at import. A pair
#                                             that is there and refused is a warning
#                                             on every run, and so is one that was
#                                             NOT built against the wheel's own Dear
#                                             ImGui headers (`ok;` and what it was
#                                             built against).
#
# PPTMSTR_TYPESET_DEPS=1 asks for the built pair although an imtypeset is installed:
# the development override, for a library built from a commit nobody has published.
# The pair's package directory is then also put first on PYTHONPATH, because the
# installed package is otherwise the one imported and it reads no variable. That is
# exported to tests and scripts, which do not go through pptmstr's entry point, and
# NOT to `make run`: pptmstr sets the pair and the path for its own process and
# takes them back before a session starts, so no session inherits them.
#
# `make typeset-env` prints what a recipe gets and, on standard error, why.
TYPESET_DIR     ?= .deps/imtypeset
TYPESET_LIBRARY := $(TYPESET_DIR)/libimtypeset_bundle.so
TYPESET_PACKAGE := $(TYPESET_DIR)/pysnap
TYPESET_SET     := $(strip $(foreach v,IMTYPESET_LIBRARY IMTYPESET_PYTHON,$(if $(filter undefined,$(origin $(v))),,$(v))))
TYPESET_OFF     := $(filter-out 0,$(strip $(IMSCRIBE_NO_TYPESET)))
TYPESET_ASKED   := $(filter-out 0,$(strip $(PPTMSTR_TYPESET_DEPS)))
# `imtypeset <version>` where one is installed in .venv, and empty where none is
# (`pptmstr.pairing.installed`, which asks as imscribe does).
ifeq ($(wildcard $(PY)),)
TYPESET_INSTALLED :=
else
TYPESET_INSTALLED := $(shell $(PY) scripts/typeset_deps.py installed 2>/dev/null)
endif
# The built pair is looked at where no distribution is installed, and beside
# one only when it is asked for.
TYPESET_PAIR_WANTED := $(if $(TYPESET_INSTALLED),$(TYPESET_ASKED),yes)
# The PYTHONPATH the caller gave, before the pair's package may be put first on it.
TYPESET_CALLER_PYTHONPATH := $(PYTHONPATH)
TYPESET_CALLER_HAS_PYTHONPATH := $(filter-out undefined,$(origin PYTHONPATH))
ifneq ($(TYPESET_OFF),)
TYPESET_WHY := IMSCRIBE_NO_TYPESET is set: no library is looked for and none is exported
ifneq ($(TYPESET_SET),)
# imscribe still loads a library IMTYPESET_LIBRARY names under its switch; pptmstr
# and the test run take both out of their own environment (pptmstr.pairing.withhold).
TYPESET_WHY := $(TYPESET_WHY); $(TYPESET_SET) set as well, and taken out of the environment of pptmstr and of a test run, so no library is loaded
$(warning IMSCRIBE_NO_TYPESET is set and so is $(TYPESET_SET): pptmstr and the test run take $(TYPESET_SET) out of their own environment, so no library is loaded. A script under scripts/ that does not call pptmstr.pairing.adopt() is not covered: unset $(TYPESET_SET) for it)
endif
else ifneq ($(TYPESET_SET),)
TYPESET_WHY := $(TYPESET_SET) set by the caller and left exactly as set
ifneq ($(TYPESET_INSTALLED),)
TYPESET_WHY := $(TYPESET_WHY); $(TYPESET_INSTALLED) is installed and reads neither variable, so it is what runs
ifeq ($(strip $(IMTYPESET_LIBRARY)),)
$(warning IMTYPESET_LIBRARY= does NOT run without the library here: $(TYPESET_INSTALLED) is installed and reads neither variable. IMSCRIBE_NO_TYPESET=1 is how to run without it)
endif
endif
else ifneq ($(TYPESET_PAIR_WANTED),)
ifeq ($(wildcard $(TYPESET_DIR)),)
TYPESET_WHY := there is no $(TYPESET_DIR); 'make deps' builds the pair
else ifeq ($(wildcard $(PY)),)
TYPESET_WHY := there is no $(PY) to check $(TYPESET_DIR) with; 'make bootstrap' first
else
TYPESET_WHY := $(shell $(PY) scripts/typeset_deps.py pair --pair $(TYPESET_DIR) 2>&1)
ifneq ($(filter ok ok;,$(firstword $(TYPESET_WHY))),)
export IMTYPESET_LIBRARY := $(abspath $(TYPESET_LIBRARY))
export IMTYPESET_PYTHON  := $(abspath $(TYPESET_PACKAGE))
TYPESET_HEADERS := $(wordlist 2,$(words $(TYPESET_WHY)),$(TYPESET_WHY))
TYPESET_WHY := the pair in $(TYPESET_DIR), built from the commit imtypeset.ref names
# `make run` is given none of what is exported here (RUN_ENV): pptmstr's entry
# point does the same for its own process and takes it back out before a session
# starts (pptmstr.pairing.adopt, release), where an exported value would be
# inherited by every session as the caller's.
RUN_ENV := -u IMTYPESET_LIBRARY -u IMTYPESET_PYTHON
ifneq ($(TYPESET_INSTALLED),)
export PYTHONPATH := $(abspath $(TYPESET_PACKAGE))$(if $(PYTHONPATH),:$(PYTHONPATH))
RUN_ENV += $(if $(TYPESET_CALLER_HAS_PYTHONPATH),PYTHONPATH=$(TYPESET_CALLER_PYTHONPATH),-u PYTHONPATH)
TYPESET_WHY := $(TYPESET_WHY), asked for by PPTMSTR_TYPESET_DEPS in place of the installed $(TYPESET_INSTALLED), its package first on PYTHONPATH (for tests and scripts; `make run` leaves it to pptmstr)
endif
ifneq ($(TYPESET_HEADERS),)
$(warning $(TYPESET_HEADERS))
TYPESET_WHY := $(TYPESET_WHY); $(TYPESET_HEADERS)
endif
else
$(warning the built imtypeset pair is NOT exported$(if $(TYPESET_INSTALLED), and the installed $(TYPESET_INSTALLED) is what runs, and typeset panes fall back): $(TYPESET_WHY))
endif
endif
ifeq ($(TYPESET_INSTALLED),)
ifeq ($(origin IMTYPESET_LIBRARY),undefined)
TYPESET_WHY := no imtypeset is installed, which installing pptmstr's requirements brings; $(TYPESET_WHY)
endif
endif
else
TYPESET_WHY := $(TYPESET_INSTALLED) is installed, and imscribe finds it by itself
endif
export TYPESET_WHY

# What installs into .venv: uv when there is one, as bootstrap.sh chooses, since
# a venv uv made has no pip in it. --reinstall-package because uv may otherwise
# keep its cached build of a directory whose version number did not change.
ifneq ($(shell command -v uv 2>/dev/null),)
INSTALL_IMSCRIBE := uv pip install --python $(PY) --reinstall-package imscribe
else
INSTALL_IMSCRIBE := $(PIP) install
endif

.DEFAULT_GOAL := help

help:              ## this list
	@echo "pptmstr targets:"
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
	  | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'
	@echo
	@echo "display: HEADLESS=$(HEADLESS)$(if $(GUI), — window targets run under: $(GUI))"

# The second line is for a worktree made by `make worktree`, whose .venv borrows the
# packages of the checkout it was made from. It fails once this tree's pyproject.toml
# declares different dependencies from that checkout's, which is the one case where a
# borrowed environment gives wrong answers quietly. Silent for an installed .venv.
venv-check:
	@test -x $(PY) || { echo "no ./.venv — run 'make bootstrap' first"; exit 1; }
	@$(PY) scripts/worktree.py check

gui-check:
ifeq ($(HEADLESS),1)
	@command -v xvfb-run >/dev/null 2>&1 || { \
	  echo "no DISPLAY, and xvfb-run is not installed, so no window can open."; \
	  echo "    sudo apt install xvfb                 # then re-run this target"; \
	  echo "    make HEADLESS=0 <target>              # if you do have a display"; \
	  exit 1; }
endif

bootstrap:         ## probe, create .venv, install (from the release lock when there is one), try merman, smoke test
	./bootstrap.sh

# The release lock, requirements-dev.lock and requirements.lock (scripts/lock.py
# says what each is). The one target here that needs the network and uv: it
# refuses in a sentence without either, and replaces both files or neither. It
# keeps every version the current lock holds unless UPGRADE=1. UV names a uv
# that is not on PATH.
UV      ?= uv
UPGRADE ?=
lock: venv-check   ## resolve the release lock with uv (network); UPGRADE=1 takes the newest
	$(PY) scripts/lock.py lock --uv "$(UV)" $(if $(filter-out 0,$(strip $(UPGRADE))),--upgrade)

lock-check: venv-check ## offline: the release lock agrees with pyproject.toml
	$(PY) scripts/lock.py check

# What `check` runs: the same, and a pass where no lock has been written yet.
lock-gate: venv-check
	@$(PY) scripts/lock.py check --if-present

# The development override, and no part of an install: imscribe from source at the
# commit imscribe.ref names, in place of the published one in .venv, and the imtypeset
# library built from the commit imtypeset.ref names, for working against a commit
# nobody has published. IMSCRIBE_REPO, IMTYPESET_REPO, IMGUI_BUNDLE_REPO and
# IMGUI_REPO name where to fetch from (scripts/typeset_deps.py lists them), and
# IMTYPESET_BUNDLE_HEADERS=stand-in asks for upstream Dear ImGui's headers where the
# wheel's fork cannot be fetched (BUILT-FROM records which were used);
# IMSCRIBE_PIP_ARGS is added to the install, e.g. "--no-deps --no-index
# --no-build-isolation" where no package index is reachable -- which works in a
# .venv that already holds imscribe's build backend and what imscribe requires.
# Beside an installed imtypeset the pair it builds is used only when
# PPTMSTR_TYPESET_DEPS=1 asks. `make bootstrap` puts the published imscribe back: it
# keeps an existing .venv, and reinstalls from the index an imscribe or imtypeset in
# it that was not installed by name (`pptmstr.pairing.unpublished`).
deps: venv-check   ## development override: imscribe and the imtypeset library, from source
	$(PY) scripts/typeset_deps.py imscribe
	$(INSTALL_IMSCRIBE) $(IMSCRIBE_PIP_ARGS) .deps/imscribe
	$(PY) scripts/typeset_deps.py verify
	$(PY) scripts/typeset_deps.py library

typeset-env:       ## where a recipe here finds the imtypeset library, and why
	@echo "IMTYPESET_LIBRARY=$${IMTYPESET_LIBRARY-}"
	@echo "IMTYPESET_PYTHON=$${IMTYPESET_PYTHON-}"
	@echo "IMSCRIBE_NO_TYPESET=$${IMSCRIBE_NO_TYPESET-}"
	@echo "PYTHONPATH=$${PYTHONPATH-}"
	@echo "# $$TYPESET_WHY" >&2

# A sibling checkout on BRANCH with a .venv that borrows this one's packages, so it
# costs no install. BASE defaults to this checkout's HEAD. scripts/worktree.py says
# what borrowing costs and when to run ./bootstrap.sh there instead.
BRANCH ?=
BASE   ?=
worktree: venv-check   ## a linked worktree for a feature: BRANCH=name [BASE=ref]
	@test -n "$(BRANCH)" || { echo "usage: make worktree BRANCH=name [BASE=ref]"; exit 2; }
	@$(PY) scripts/worktree.py create "$(BRANCH)" $(if $(BASE),--base "$(BASE)")

probe:             ## stdlib-only environment diagnosis (no venv needed)
	@python3 scripts/probe.py --stage pre

smoke: venv-check gui-check   ## post-install probe: imports + a real window
	@$(PY) scripts/probe.py --stage post

run: venv-check gui-check     ## launch the orchestrator
	$(GUI) $(if $(RUN_ENV),env $(RUN_ENV)) $(PY) -m pptmstr

# Both of these start the application, and neither starts it on the operator's own
# configuration: each script points XDG_CONFIG_HOME and CLAUDE_CONFIG_DIR at a
# directory it makes and names before `app.main` runs. A start that is not `--fake`
# moves board logs and recalls the fleet, and `bench` is one.
# tests/test_scripts_stay_out_of_the_real_config.py holds every script to it.
bench: venv-check gui-check   ## measure idling CPU and cross-thread wake latency
	$(GUI) $(PY) scripts/bench_idle.py

shot: venv-check gui-check    ## render the UI to shots/shot.png
	$(GUI) $(PY) scripts/screenshot.py --argv --fake

# For a DISPLAY that is set and cannot be reached, which `HEADLESS` cannot see: it
# is computed from DISPLAY being empty. A sandbox that refuses socket(AF_UNIX) is
# that case, and `xvfb-run` is no way out of it either -- its server listens on a
# unix socket, so it hangs there rather than failing. scripts/xvfb_shot.sh says
# what it does instead. SHOT_ARGS reaches screenshot.py as written, so a quoted
# window name survives: make shot-xvfb SHOT_ARGS='--focus "NEEDS YOU"'.
FOCUS ?=
OUT   ?= shots/shot.png
shot-xvfb: venv-check         ## the same on a private Xvfb: FOCUS=BOARD OUT=shots/x.png
	scripts/xvfb_shot.sh --out $(OUT) $(if $(FOCUS),--focus $(FOCUS)) $(SHOT_ARGS)

# Two passes, and both always run: everything not marked `serial` across
# PYTEST_WORKERS (pytest-xdist, worksteal), then the `serial` tests in one process with
# the machine to themselves. The target fails with the first pass's status if it
# failed, else the second's. Exit 5 is pytest's "no tests collected", which the
# second pass gives whenever nothing is marked serial, so it counts as a pass there
# and only there. `test-serial` is the whole suite in one process.
# Four, not one per core: some tests start a pytest of their own, and one per core
# took a shared host to load 34 on 16 cores. PYTEST_WORKERS=auto is one per core.
PYTEST_WORKERS ?= 4
test: venv-check   ## pytest in parallel, then the serial-marked tests; IMSCRIBE_NO_TYPESET=1 runs it without the typesetting library
	$(PY) -m pytest -q -n $(PYTEST_WORKERS) --dist worksteal -m "not serial"; parallel=$$?; \
	$(PY) -m pytest -q -m serial; serial=$$?; \
	if [ $$serial -eq 5 ]; then serial=0; fi; \
	if [ $$parallel -ne 0 ]; then exit $$parallel; fi; \
	exit $$serial

test-serial: venv-check ## the whole suite in one process, as before the parallel run
	$(PY) -m pytest -q

lint: venv-check   ## ruff check + black --check
	.venv/bin/ruff check pptmstr scripts tests
	.venv/bin/black --check pptmstr scripts tests

# The only target here that writes source files, and the only one that can cross a
# file boundary the task board relies on. A team run had one agent reformat another
# agent's untracked file -- untracked, so `git checkout` had nothing to restore from
# and there was no revert path at all. Tree-wide *reading* is not the hazard and is
# how an unowned failure becomes visible in the first place; tree-wide *writing* is.
format: venv-check ## black, in place, across the whole tree
	.venv/bin/black pptmstr scripts tests

# The safe path made the easy one, so an agent formatting its own work does not have
# to know the invocation. Several files may be given: `make format-file FILE="a b"`.
format-file: venv-check ## black, in place, on FILE= only
	@test -n "$(FILE)" || { echo 'usage: make format-file FILE=path/to/file.py'; exit 2; }
	.venv/bin/black $(FILE)

typecheck: venv-check ## mypy over the application
	.venv/bin/mypy pptmstr

# Widened coverage, deliberately outside `check` for now. `lint` reads all three
# directories and `typecheck` reads one, so a tree that passes `make check` has had
# two thirds of itself typechecked by nobody -- but turning that on is not the
# one-line change it looks like: at the strictness `pyproject.toml` sets for the
# application, `scripts/` and `tests/` carry several hundred findings, most of them
# missing annotations on test functions rather than defects.
#
# A separate target rather than a widened gate, because the two honest options are
# to fix the backlog or to relax the settings for these directories, and both are
# decisions rather than a Makefile edit. This makes the number visible to whoever
# takes it, which is the thing that was missing.
typecheck-all: venv-check ## mypy over the application, scripts and tests
	.venv/bin/mypy pptmstr scripts tests

# The differential probe against `/bin/bash`, in full. Outside `check` because it
# shells out tens of thousands of times. `make test` already runs two of its arms:
# all of `NAMED`, the cases somebody worked out and the arm measured to catch a
# real mutation, and a sample of what `biased()` generates. What this
# adds is the exhaustive and sampled arms and the rest of the biased one, which
# cover the mistakes nobody thought of.
#
# Run it after any edit to `_split_segments`, `_METACHARACTERS` or `_SEPARATORS`.
# The suite can tell you the splitter still handles the cases we know about; only
# this can tell you it still agrees with the shell.
verify: venv-check ## the full bash differential probe for the segment split
	$(PY) scripts/verify_split_against_bash.py

check: lint typecheck lock-gate test   ## everything the CI gate would run

clean:
	rm -rf .mypy_cache .ruff_cache .pytest_cache dist
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
