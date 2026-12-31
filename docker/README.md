# Docker Commands

## Docker Build

```bash
# Build all services
VERSION=dev docker compose -f docker-compose.build.yaml build

# Build a specific service alone
VERSION=dev docker compose -f docker-compose.build.yaml build frontend

# Build optional services also
VERSION=dev docker compose -f docker-compose.build.yaml --profile optional build
```

## Docker Run

**NOTE**: First copy `sample.*.env` files to `*.env` and update as required.

```bash
# Up all services
VERSION=dev docker compose -f docker-compose.yaml up -d

# Up a specific service alone
VERSION=dev docker compose -f docker-compose.yaml up -d frontend

# Up optional services also
VERSION=dev docker compose -f docker-compose.yaml --profile optional up -d
```

Now access frontend at http://frontend.unstract.localhost

## Overriding a service's config

By making use of the [merge compose files](https://docs.docker.com/compose/how-tos/multiple-compose-files/merge/) feature its possible to override some configuration that's used by the services.

Copy and rename the `sample.compose.override.yaml` to `compose.override.yaml` and update it as necessary.

```bash
cp sample.compose.override.yaml compose.override.yaml

# Configuration in docker-compose.yaml gets overridden
VERSION=dev docker compose -f docker-compose.yaml -f compose.override.yaml up -d
```

This can be useful during development to:

- Not run some memory intensive services
- Use commands with different arguments to save resources
- Mount additional volumes or define additional env to configure behaviour

## Published ports are local-only

The main compose files publish every service port on `127.0.0.1` only, so the
backend, database, Redis, MinIO's API and console ports, RabbitMQ, the Traefik
dashboard and the debugger ports can be reached from this machine but not from
the network. Containers reach each other by service name on `unstract-network`,
so this binding does not affect them.

On Linux this holds from Docker Engine 28.0. Older engines let another host on
the same local network reach ports published on `127.0.0.1` (fixed in 28.0.0,
moby/moby#49325), so upgrade Docker if the machine shares a network you do not
trust.

Traefik's port `80` is the exception: it stays on all interfaces. Besides the UI
and API at `http://frontend.unstract.localhost`, Traefik also routes, by host
name, to the MinIO console (`minio.unstract.localhost`) and to Flipt
(`feature-flag.unstract.localhost`). Anyone who can reach port `80` can reach
those two by sending that `Host` header. Flipt has no login, so if port `80` is
reachable from an untrusted network, block it in a network firewall or Docker's
`DOCKER-USER` iptables chain (`ufw` and `firewalld` rules do not apply to ports
Docker publishes).
Changing the shipped MinIO credentials (`minio` / `minio123`) protects MinIO
only. They are in several `.env` files (find them with
`grep -rl minio123 --include=.env --include=essentials.env .`) and in the
`minio-bootstrap` command in `docker-compose-dev-essentials.yaml`, and every
copy must change together.

The connector test databases in `docker/connector/` are a separate stack and
still publish on all interfaces: connectors run inside containers and reach
them through the host.

**If you already have a `docker/compose.override.yaml`**, check its `ports:`
entries. Compose adds them to the `127.0.0.1` ones instead of replacing them, so
an entry such as `"3001:3001"` publishes the same port twice and Docker refuses
to start that container. `run-platform.sh` stops with the affected ports listed.
Delete those entries (the base files already publish the ports locally), or use
`!override` as below.

The upgrade that brings this change in (`./run-platform.sh -u`) runs the
previous copy of the script, which has no such check. With an affected override
that run fails at the start step with an error such as
`failed to bind host port 127.0.0.1:3001/tcp: address already in use`. Fix the
override as above, then run `./run-platform.sh -u` again.

To reach a service from another machine, publish it again in your
`compose.override.yaml`. Use `!override` (Docker Compose v2.24.4+): without it
Compose appends your entry to the existing `127.0.0.1` one instead of replacing
it.

```yaml
services:
  backend:
    ports: !override
      - "8000:8000"
```

Only do this on a trusted network. These ports have no authentication in front
of them beyond what each service does itself.

## Traefik serves plain HTTP

The bundled Traefik listens on port `80` with no certificate, so logins, API keys
and documents are not encrypted on the way to it. That is fine on this machine
(`http://frontend.unstract.localhost`). For any other use, put a load balancer or
reverse proxy that terminates TLS in front of it, and let only that proxy reach
port `80` (see the firewall note above). It then decides the TLS version and the
key exchange, including post-quantum `X25519MLKEM768`, that clients get.

## Development with Docker Compose Watch

[Docker Compose Watch](https://docs.docker.com/compose/how-tos/file-watch/) (available in Docker Compose v2.22.0+) enables a streamlined development workflow by automatically syncing code changes to containers and restarting services as needed.

### Setting Up Watch Mode

1. Ensure you're using Docker Compose v2.22.0 or higher

   ```bash
   docker compose version
   ```

2. Create your `compose.override.yaml` with watch configurations

   ```bash
   cp sample.compose.override.yaml compose.override.yaml
   ```

3. Start services with watch mode enabled

   ```bash
   VERSION=dev docker compose -f docker-compose.yaml -f compose.override.yaml watch
   ```

> **NOTE**: Make sure to specify the build definitions also in your `compose.override.yaml` file or specify [docker-compose.build.yaml](/docker/docker-compose.build.yaml) while running the above command.

### Example Workflow

1. Start services with watch mode:

   ```bash
   VERSION=dev docker compose -f docker-compose.yaml -f compose.override.yaml watch
   ```

2. Make changes to your code - they're automatically synced and services restart as needed

3. View logs: `docker compose logs -f [service_name]`

## Debugging Containers

Enable debugpy by adding `compose.debug.yaml`:

```bash
VERSION=dev docker compose -f docker-compose.yaml -f compose.override.yaml -f compose.debug.yaml watch
```

Debug ports per service:

| Service | Port |
|---------|------|
| backend | 5678 |
| runner | 5679 |
| platform-service | 5680 |
| prompt-service | 5681 |
| **V2 Workers** | |
| worker-pg-fileproc | 5682 |
| worker-pg-callback | 5683 |
| worker-pg-orchestrator-api | 5684 |
| worker-pg-orchestrator-general | 5685 |
| worker-pg-notification | 5686 |
| worker-log-stream-consumer | 5687 |
| worker-pg-scheduler | 5688 |

### VSCode Configuration

Example `launch.json` to attach to the `backend` container:

```json
{
  "name": "Docker: Backend Remote Debug",
  "type": "debugpy",
  "request": "attach",
  "connect": { "host": "localhost", "port": 5678 },
  "pathMappings": [
    { "localRoot": "${workspaceFolder:unstract}/backend", "remoteRoot": "/app" },
    { "localRoot": "${workspaceFolder:unstract}/unstract", "remoteRoot": "/unstract" }
  ],
  "justMyCode": false,
  "django": true
}
```

See [VSCode docs](https://code.visualstudio.com/docs/devcontainers/attach-container#_attach-to-a-docker-container) for more details.

## `src` Folder Layout and `gunicorn`

For the following project structure:

```bash
scheduler
  |- src
  |   |- unstract
  |       |- scheduler
  |           |- main.py
  |- uv.lock
  |- pyproject.toml
```

This will install the project to:

```bash
.venv/lib/python3.12/site-packages/unstract/scheduler/main.py
```

This will allow `gunicorn` to refer the package directly as:

```bash
$ gunicorn "-c" "python:unstract.scheduler.config.gunicorn" "unstract.scheduler.main:app"
```
