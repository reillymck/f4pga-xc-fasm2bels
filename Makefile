# Copyright 2021-2022 F4PGA Authors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
# SPDX-License-Identifier: Apache-2.0

SHELL=bash
FASM2BELS_PYTHON_SRCS=$(shell find fasm2bels -name "*py")
TOP_DIR := $(realpath $(dir $(lastword $(MAKEFILE_LIST))))
VENV_DIR ?= .venv
VENV_VARS := $(TOP_DIR)/.env.local
UV_ADD_ENV := $(if $(wildcard $(VENV_VARS)),--env-file $(VENV_VARS),)

# Find UV for python environment and package management. Install if DNE
UV := $(or $(shell command -v uv),UV_MISSING)
ifeq ($(UV),UV_MISSING)
    $(shell curl -LsSf https://astral.sh/uv/install.sh | sh >/dev/null)
    UV := $(or $(shell source ~/.local/bin/env && command -v uv),$(error uv is not installed))
endif
UV_RUN = $(UV) run $(UV_ADD_ENV) --project $(TOP_DIR)

# Dependency variables to prevent duplicate installs
INTERCHANGE_SCHEMA_PATH ?= $(TOP_DIR)/third_party/interchange/
_SCHEMAS := DeviceResources.capnp LogicalNetlist.capnp PhysicalNetlist.capnp References.capnp
INTERCHANGE_SCHEMAS := $(foreach schema,$(_SCHEMAS),$(abspath $(INTERCHANGE_SCHEMA_PATH)/$(schema)))

XRAY_PATH ?= $(TOP_DIR)/third_party/prjxray
XRAY_DB_PATH ?= $(TOP_DIR)/third_party/prjxray-db
YOSYS_PATH ?= $(XRAY_PATH)/third_party/yosys

CAPNP_JAVA := $(or $(shell command -v capnpc-java), capnpc-java)
PREFIX ?= /usr/local

SUBMAKE_JOBS = $(if $(findstring jobserver,$(MAKEFLAGS)),,-j$$(nproc))

build: env $(XRAY_DB_PATH)/README.md $(YOSYS_PATH)/yosys $(XRAY_PATH)/build/tools/bitread

env: $(VENV_DIR)/bin/activate

clean:
	git submodule deinit -f --all
	rm -rf third_party/interchange
	rm -rf $(VENV_DIR) $(VENV_VARS)
	rm -rf tests/clockInfo.txt
	@echo -e "\e[31mRemoved virtual environment. Run 'deactivate' in your shell for changes to take effect.\e[0m"

$(XRAY_PATH)/README.md $(XRAY_DB_PATH)/README.md $(YOSYS_PATH)/README.md &:
	git submodule update --init --recursive

# F2B may use more than just bitread, but for this makefile, we assume the other binaries are built correctly if bitread is built.
$(XRAY_PATH)/build/tools/bitread: $(XRAY_PATH)/README.md
	$(MAKE) -C $(XRAY_PATH) ALLOW_ROOT=1 build $(SUBMAKE_JOBS)

$(YOSYS_PATH)/yosys: $(YOSYS_PATH)/README.md
	$(MAKE) -C $(YOSYS_PATH) $(SUBMAKE_JOBS)

capnproto_java: $(CAPNP_JAVA)
# Auto rebuild capnproto-java if capnproto is updated by apt
$(CAPNP_JAVA): $(shell command -v capnp) 
	$(eval TEMP_DIR := $(shell mktemp -d))
	git clone https://github.com/capnproto/capnproto-java $(TEMP_DIR)
	$(MAKE) -C $(TEMP_DIR)
	$(MAKE) -C $(TEMP_DIR) install || \
	  @echo "Did you run with sudo? To install to local environment, run 'make capnproto_java PREFIX=$(VENV_DIR)'""; \
	  exit 1;
	@rm -rf $(TEMP_DIR)
#   Update env variable for capnp schema, if it not already present
	ifeq ($(shell grep -Fx "JAVA_SCHEMA=$(PREFIX)/include/capnp/" "$(VENV_VARS)" 2>/dev/null),)
		flock $(VENV_VARS) -c 'printf "\n%s\n" "JAVA_SCHEMA=$(PREFIX)/include/capnp/" >> "$(VENV_VARS)"'
	endif

$(VENV_VARS):
	echo "INTERCHANGE_SCHEMA_PATH=$(INTERCHANGE_SCHEMA_PATH)" > $@
	echo "XRAY_PATH=$(XRAY_PATH)" >> $@
	echo "XRAY_DB_PATH=$(XRAY_DB_PATH)" >> $@
	echo "YOSYS_PATH=$(YOSYS_PATH)" >> $@

$(INTERCHANGE_SCHEMA_PATH): | $(VENV_VARS)
	mkdir -p $@

# Known working commit: c985b4648e66414b250261c1ba4cbe45a2971b1c
# F2B does not have very thorough tests, so it is possible that schema changes aren't all accounted for.
# TODO: Consider making python-fpga-interchange an optional, fallback dep and migrate to recreating
# 		the data structures in RapidWright instead. 1) Replaces interchange export and better guarantees
# 		exported design's compatibility with RapidWright. 2) Exporting to Vivado DCP feature will 
# 		be a one-line add. 
#		Keep python-fpga-interchange to preserve an interchange export option that is fully open-source.
$(INTERCHANGE_SCHEMAS): %.capnp: | $(INTERCHANGE_SCHEMA_PATH)
	curl -L https://raw.githubusercontent.com/chipsalliance/fpga-interchange-schema/refs/heads/main/interchange/$(notdir $@) -o $@

# Capnproto-java, Interchange schemas, prjxray, and prjxray-db are required pre-reqs. 
# Not full-proof, but assume the project has been checked out without errors if the README exists.
$(VENV_DIR)/bin/activate: | $(CAPNP_JAVA) $(INTERCHANGE_SCHEMAS) $(XRAY_PATH)/README.md
	$(UV) sync

format: | $(VENV_DIR)/bin/activate
	$(UV_RUN) -m isort -j $$(nproc) ./tests ./fasm2bels
	$(UV_RUN) -m black -q ./tests ./fasm2bels
	

ifndef VIVADO_PATH
_VIVADO := $(or $(shell command -v vivado),VIVADO_MISSING)
  ifneq ($(_VIVADO),VIVADO_MISSING)
    VIVADO_PATH := $(shell dirname $(_VIVADO))
  endif
endif

test-py: | $(XRAY_DB_PATH)/README.md $(YOSYS_PATH)/yosys $(XRAY_PATH)/build/tools/bitread
ifndef VIVADO_PATH
	$(error VIVADO_PATH is not set and is needed for fasm2bels tests)
endif
	$(UV_RUN) -m unittest -f
	$(UV_RUN) -m doctest ./fasm2bels/lib/parse_xdc.py

.PHONY: env format build test-py capnproto_java build
