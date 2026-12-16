# Package Nivuus media-manager — cible de test.
#
# Les suites sont des scripts Python autonomes, pas du pytest : c'est le style
# du depot installer, et il ne demande rien d'autre que python3 + PyYAML.
#
# NIVUUS_INSTALLER_DIR fait valider le manifeste par le VRAI parseur du moteur
# (installer/packages/manifest.py) au lieu de la reverification locale. C'est
# la verification qui fait autorite ; la locale existe pour que le depot reste
# testable seul.
#   make test NIVUUS_INSTALLER_DIR=$$HOME/Projects/Nivuus/packages/installer

PACKAGE_DIR := $(CURDIR)
PYTHON ?= python3
NODE ?= node

.PHONY: test help

help:
	@grep -E '^[a-zA-Z_-]+:.*' $(MAKEFILE_LIST) | sed 's/:.*//' | sort

test:
	@for t in test_compose_portable test_compose_tools test_manifest_contract \
	          test_maintenance_units test_arr_api test_queue_policy \
	          test_tdarr_flow test_deploy_tdarr \
	          test_downloads_purge test_quarantine test_import_guard \
	          test_replacement_search test_reset_error_entry test_reset_error_run \
	          test_reset_error_rows test_reset_error_storage test_reset_error_trust \
	          test_masked_units \
	          test_update_wanted test_run_log test_atomic_env \
	          test_install_hook test_retired test_data_dirs test_safe_copy test_safe_copy_writes \
	          test_recycle_bin test_delay_profile test_fail_downloads \
	          test_activate_hook test_activate_waves test_recyclarr_reload test_lingarr_setup test_subtitles test_profiles; do \
	    echo "--- $$t"; \
	    $(PYTHON) $(PACKAGE_DIR)/tests/$$t.py || exit 1; \
	done
	@echo "--- tdarr_plugins"
	@$(NODE) --test $(PACKAGE_DIR)/tests/tdarr_plugins.test.cjs $(PACKAGE_DIR)/tests/tdarr_stream_plugins.test.cjs \
	  $(PACKAGE_DIR)/tests/tdarr_audio_language_plugins.test.cjs
