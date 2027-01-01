# Muse Thing development helpers. Yocto builds run inside kas-container.
export KAS_CONTAINER_ENGINE := env_var_or_default('KAS_CONTAINER_ENGINE', 'docker')
flashthing := env_var_or_default('FLASHTHING_CLI', 'flashthing-cli')
target := "musething"

# Start the laptop simulator on http://127.0.0.1:8787/
sim *args="--host 0.0.0.0 --port 3000":
  python3 -m musething --sim {{args}}

# Run the host test suite
test:
  python3 -m unittest discover -s tests -v

# Run the flasher ZIP reader, page logic, and local server tests
flasher-test:
  node --test tests/flasher-zip.test.mjs tests/flasher-core.test.mjs tests/flasher-server.test.mjs

# Serve the web flasher on http://localhost:8000/flasher/
flasher-serve *args="":
  node scripts/serve-flasher.mjs {{args}}

# Fetch the pinned Muse SDK, build it in a venv, run the SDK contract tests
sdk-check:
  sh scripts/sdk-check.sh

# Check the host before a kas-container build
preflight *args="":
  sh scripts/build-preflight.sh {{args}}

# Run the device self-check (use --json for machine-readable output)
doctor *args="":
  python3 -m musething.doctor {{args}}

# Syntax check the Python package and web app
check:
  python3 -m compileall -q musething tests
  node --check web/app.js

# Fetch layers and build images + OTA wrappers
build:
  kas-container build kas/{{target}}.yml

# Open a bitbake shell for the same config
shell:
  kas-container shell kas/{{target}}.yml

# Flash a first-install zip over USB mask-rom mode
flash image="musething-prod-image":
  {{flashthing}} build/tmp/deploy/images/superbird/{{image}}-superbird-flashthing.zip

# Remove bitbake output (layer clones and ccache survive)
clean-build:
  rm -rf build
