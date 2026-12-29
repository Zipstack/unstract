# Tool Registry

## Overview

The Tool Registry reads the tool definitions the platform lists on the `Workflows` page. Set the env `TOOL_REGISTRY_CONFIG_PATH` to the directory holding the registry files wherever this library is imported and used.

### Registry files

- `registry.yaml` lists the registered tool images.
- `public_tools.json` holds the definitions of the public tools.
- `private_tools.json` holds the definitions of tools visible only to the running Unstract instance. This file is not tracked by git.

## Running registry tools

Tools in these files ran in their own container through the tool runner, which is not part of the platform. A workflow that uses one of them fails with an explicit error saying that running tools through the tool runner is no longer supported. Replace the tool with one exported from Prompt Studio.
