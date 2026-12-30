# Tool Registry

## Overview

The Tool Registry reads the registry tool definitions. Set the env `TOOL_REGISTRY_CONFIG_PATH` to the directory holding the registry files wherever this library is imported and used.

### Registry files

- `public_tools.json` holds the definitions of the public tools.
- `private_tools.json` holds the definitions of tools visible only to the running Unstract instance. This file is not tracked by git.

## Running registry tools

Only tools exported from Prompt Studio can run in a workflow. Registry tools cannot be added to a workflow, and a workflow that already uses one fails with `ContainerToolNotSupportedError`, which names the tool and asks for it to be replaced with a tool exported from Prompt Studio. The definitions stay so that such workflows still load.
