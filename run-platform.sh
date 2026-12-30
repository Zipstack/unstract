#!/usr/bin/env bash

set -o nounset # exit if a variable is not set
set -o errexit # exit for any command failure"

# text color escape codes (\033 == \e but OSX doesn't respect the \e)
blue_text='\033[94m'
green_text='\033[32m'
red_text='\033[31m'
default_text='\033[39m'
yellow_text='\033[33m'

# set -x/xtrace uses PS4 for more info
PS4="$blue_text"'${0}:${LINENO}: '"$default_text"


debug() {
  if [ "$opt_verbose" = true ]; then
    echo $1
  fi
}

check_dependencies() {
  if ! command -v git &> /dev/null; then
    echo "$red_text""git not found. Exiting.""$default_text"
    exit 1
  fi
  if ! command -v python3 &> /dev/null; then
    echo "$red_text""python3 not found. Exiting.""$default_text"
    exit 1
  fi
  if ! command -v docker &> /dev/null; then
    echo "$red_text""docker not found. Exiting.""$default_text"
    exit 1
  fi
  if ! docker info >/dev/null 2>&1; then
    echo "$red_text""Cannot connect to the Docker daemon.""$default_text"
    case "$(uname -s)" in
      Linux*)
        echo "  On Linux (daemon access via the 'docker' group):"
        echo "    - Check group membership:    getent group docker"
        echo "    - Add your user to it:       sudo usermod -aG docker \$USER"
        echo "    - Activate in current shell: newgrp docker"
        echo "    - For new shells, a full desktop logout (not just terminal close) is required."
        ;;
      Darwin*)
        echo "  On macOS: ensure Docker Desktop is running (whale icon in the menu bar)."
        ;;
      MINGW*|MSYS*|CYGWIN*)
        echo "  On Windows: ensure Docker Desktop is running and WSL integration is enabled if applicable."
        ;;
      *)
        echo "  Ensure the Docker daemon is running and your user can reach its socket."
        ;;
    esac
    exit 1
  fi
  # Docker Engine before 28.0 on Linux lets hosts on the same network reach
  # ports published on 127.0.0.1 (moby/moby#49325). Warn, never fail: the
  # version string is not always numeric, and an old engine still runs.
  if [ "$(uname -s)" = "Linux" ]; then
    docker_server_version=$(docker version --format '{{.Server.Version}}' 2>/dev/null || true)
    docker_server_major=${docker_server_version%%.*}
    case "$docker_server_major" in
      ''|*[!0-9]*) ;;
      *)
        if [ "$docker_server_major" -lt 28 ]; then
          echo -e "$yellow_text""Docker Engine $docker_server_version is older than 28.0: hosts on your network can reach the ports Unstract publishes on 127.0.0.1. Upgrade Docker, or see 'Published ports are local-only' in docker/README.md.""$default_text"
        fi
        ;;
    esac
  fi
  # For 'docker compose' vs 'docker-compose', see https://stackoverflow.com/a/66526176.
  docker compose >/dev/null 2>&1
  if [ $? -eq 0 ]; then
    docker_compose_cmd="docker compose"
  elif command -v docker-compose &> /dev/null; then
    docker_compose_cmd="docker-compose"
  else
    echo "$red_text""Both 'docker compose' and 'docker-compose' not found. Exiting.""$default_text"
    exit 1
  fi
}

display_banner() {
  # Make sure the console is huge
  if test $(tput cols) -ge 64; then
    echo " █████   █████"
    echo "░░███   ░░███ "
    echo " ░███    ░███ "
    echo " ░███    ░███ "
    echo " ░███    ░███ "
    echo " ░███    ░███ "
    echo " ░░█████████     >UNSTRACT COMMUNITY EDITION"
    echo "  ░░░░░░░░░   "
    echo ""
    sleep 1
  fi
}

display_help() {
  printf "Run Unstract platform in docker containers\n"
  echo
  echo -e "Syntax: $0 [options]"
  echo -e "Options:"
  echo -e "   -h, --help          Display help information"
  echo -e "   -e, --only-env      Only do env files setup"
  echo -e "   -p, --only-pull     Only do docker images pull"
  echo -e "   -b, --build-local   Build docker images locally"
  echo -e "   -u, --update        Update services version"
  echo -e "   -x, --trace         Enables trace mode"
  echo -e "   -V, --verbose       Print verbose logs"
  echo -e "   -v, --version       Docker images version tag (default \"latest\")"
  echo -e ""
}

parse_args() {
  while [[ $# -gt 0 ]]; do
    arg="$1"
    case $arg in
      -h | --help)
        display_help
        exit
        ;;
      -e | --only-env)
        opt_only_env=true
        ;;
      -p | --only-pull)
        opt_only_pull=true
        ;;
      -b | --build-local)
        opt_build_local=true
        ;;
      -u | --update)
        opt_update=true
        ;;
      -x | --trace)
        set -o xtrace  # display every line before execution; enables PS4
        ;;
      -V | --verbose)
        opt_verbose=true
        ;;
      -v | --version)
        if [ -z "${2-}" ]; then
          echo "No version specified."
          echo
          display_help
          exit
        else
          opt_version="$2"
        fi
        shift
        ;;
      *)
        echo "'$1' is not a known command."
        echo
        display_help
        exit
        ;;
    esac
    shift
  done

  debug "OPTION only_env: $opt_only_env"
  debug "OPTION only_pull: $opt_only_pull"
  debug "OPTION build_local: $opt_build_local"
  debug "OPTION upgrade: $opt_update"
  debug "OPTION verbose: $opt_verbose"
  debug "OPTION version: $opt_version"
}

do_git_pull() {
  if [ "$opt_update" = false ]; then
    return
  fi

  current_version=$(git describe --tags --abbrev=0)
  echo "Fetching release tags."
  git fetch --quiet --tags

  if [[ "$opt_version" == "latest" ]]; then
    target_branch=`git ls-remote --tags origin | awk -F/ '{print $3}' | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | sort -V | tail -n1`
  elif [[ "$opt_version" == "main" ]]; then
    target_branch="main"
    opt_build_local=true
    echo -e "Choosing ""$blue_text""local build""$default_text"" of Docker images from ""$blue_text""main""$default_text"" branch."
  elif [ -z $(git tag -l "$opt_version") ]; then
    echo -e "$red_text""Version not found.""$default_text"

    version_regex="^v([0-9]+)\.([0-9]+)\.([0-9]+)(-[a-zA-Z0-9]+(\.[0-9]+)?)?$"
    if [[ ! $opt_version =~ $version_regex ]]; then
      echo -e "$red_text""Version must be provided with a 'v' prefix and follow SemVer (e.g. v0.47.0).""$default_text"
    fi
    exit 1
  else
    target_branch="$opt_version"
  fi

  echo -e "Performing ""$blue_text""git checkout""$default_text"" to ""$blue_text""$target_branch""$default_text""."
  git checkout --quiet $target_branch

  echo -e "Performing ""$blue_text""git pull""$default_text"" on ""$blue_text""$target_branch""$default_text""."
  git pull --quiet $(git remote) $target_branch
}

copy_or_merge_envs() {

  local src_file="$1"
  local dest_file="$2"
  local displayed_reason="$3"

  if [ ! -e "$dest_file" ]; then
    cp "$src_file" "$dest_file"
    echo -e "Created env for ""$blue_text""$displayed_reason""$default_text"" at ""$blue_text""$dest_file""$default_text""."
  elif [ "$opt_only_env" = true ] || [ "$opt_update" = true ]; then
    python3 "$script_dir/docker/scripts/merge_env.py" "$src_file" "$dest_file"
    if [ $? -ne 0 ]; then
      exit 1
    fi
    echo -e "Merged env for ""$blue_text""$displayed_reason""$default_text"" at ""$blue_text""$dest_file""$default_text""."
  fi
}

# Reads the last INTERNAL_SERVICE_API_KEY assignment from an env file. Handles
# optional `export`, spaces around `=`, surrounding quotes and a ` #` comment
# after an unquoted value. It is a subset of docker compose's parser: escapes,
# ${VAR} interpolation and multi-line values are not handled.
read_env_internal_service_api_key_py='import re, sys
quotes = (chr(34), chr(39))
key = ""
for line in open(sys.argv[1], encoding="utf-8", errors="replace"):
    m = re.match(r"\s*(?:export\s+)?INTERNAL_SERVICE_API_KEY\s*=\s*(.*?)\s*$", line)
    if not m:
        continue
    value = m.group(1)
    if value[:1] in quotes and value[0] in value[1:]:
        value = value[1:value.index(value[0], 1)]
    else:
        value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
    key = value
print(key)'

read_internal_service_api_key() {
  # Prints the key set in env file $1, or nothing when it is absent.
  if ! python3 -c "$read_env_internal_service_api_key_py" "$1"; then
    echo -e "$red_text""Could not read INTERNAL_SERVICE_API_KEY from $1""$default_text" >&2
    return 1
  fi
}

resolve_internal_service_api_key() {
  # backend and workers must share one INTERNAL_SERVICE_API_KEY. Called for the
  # .env about to be created at $1 (also before the loop, to validate only):
  # reuse the other service's key if its .env already has one (after any merge
  # earlier in the loop), otherwise generate a fresh per-install key.
  # A reused key is copied only when it uses [A-Za-z0-9._~+/=-], which every
  # env reader takes literally; otherwise the operator is asked to change it.
  # No automated test covers this: there is no shell suite for this script.
  local existing_env existing_key
  for existing_env in "$script_dir/backend/.env" "$script_dir/workers/.env"; do
    if [ "$existing_env" != "$1" ] && [ -e "$existing_env" ]; then
      existing_key=$(read_internal_service_api_key "$existing_env") || return 1
      if [ -n "$existing_key" ]; then
        if [[ ! "$existing_key" =~ ^[A-Za-z0-9._~+/=-]+$ ]]; then
          echo -e "$red_text""INTERNAL_SERVICE_API_KEY in $existing_env may only use letters, digits and ._~+/=- to be copied into $1. Change it there, then re-run $script_dir/run-platform.sh with the same options.""$default_text" >&2
          return 1
        fi
        printf '%s\n' "$existing_key"
        return
      fi
    fi
  done
  python3 -c "import secrets; print(secrets.token_urlsafe(32))"
}

check_internal_service_api_keys() {
  # Run once every .env is written or merged: backend and workers must agree,
  # and neither should still hold the public sample value. It only warns: an
  # existing key is never rotated here. A file it cannot read stops the run,
  # since docker compose could not read it either. An empty key counts as a
  # mismatch: an empty backend key rejects every internal call, and an empty
  # workers key falls back to the sample value (worker_config.py).
  local backend_env="$script_dir/backend/.env" workers_env="$script_dir/workers/.env"
  local backend_key="" workers_key=""
  local rerun_hint="then re-run $script_dir/run-platform.sh with the same options"
  if [ -e "$backend_env" ]; then
    backend_key=$(read_internal_service_api_key "$backend_env")
  fi
  if [ -e "$workers_env" ]; then
    workers_key=$(read_internal_service_api_key "$workers_env")
  fi
  if [ -e "$backend_env" ] && [ -e "$workers_env" ] &&
    { [ "$backend_key" != "$workers_key" ] || [ -z "$backend_key" ]; }; then
    # Kept for the EXIT trap to repeat as the last thing printed.
    internal_service_api_key_warning="$red_text""WARNING: INTERNAL_SERVICE_API_KEY must be set to the same value in backend/.env and workers/.env, but it differs or is empty, so some or all worker calls to the backend will fail. Set the same new random value in both, $rerun_hint.""$default_text"
    echo -e "$internal_service_api_key_warning" >&2
  elif [ "$backend_key" == "dev-internal-key-123" ] || [ "$workers_key" == "dev-internal-key-123" ]; then
    internal_service_api_key_warning="$yellow_text""WARNING: INTERNAL_SERVICE_API_KEY is the public sample value. Set the same new random value in backend/.env and workers/.env, $rerun_hint.""$default_text"
    echo -e "$internal_service_api_key_warning" >&2
  fi
}

repeat_internal_service_api_key_warning() {
  # EXIT trap: repeat the warning after all other output when the script exits
  # with status 0, or once the services are up even if a later step fails.
  # After an earlier failure it is not repeated, so it cannot read as that
  # failure's cause.
  if { [ "$1" -eq 0 ] || [ "$services_started" = true ]; } &&
    [ -n "$internal_service_api_key_warning" ]; then
    echo -e "\n$internal_service_api_key_warning" >&2
  fi
}

setup_env() {
  # Generate Fernet Key. Refer https://pypi.org/project/cryptography/. for both backend and platform-service.
  ENCRYPTION_KEY=$(python3 -c "import secrets, base64; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())")
  DEFAULT_AUTH_KEY="unstract"
  # Check a key that will be copied before the loop creates any .env, so a stop
  # cannot leave some services set up (e.g. platform-service's ENCRYPTION_KEY)
  # and others not.
  if [ ! -e "$script_dir/backend/.env" ]; then
    resolve_internal_service_api_key "$script_dir/backend/.env" >/dev/null
  elif [ ! -e "$script_dir/workers/.env" ]; then
    resolve_internal_service_api_key "$script_dir/workers/.env" >/dev/null
  fi

  for service in "${services[@]}"; do
    for ignore_service in "${ignore_services[@]}"; do
      if [[ "$service" == "$ignore_service" ]]; then
        echo -e "Skipped env for ignored service ${blue_text}$service${default_text}"
        continue 2
      fi
    done

    sample_env_path="$script_dir/$service/sample.env"
    env_path="$script_dir/$service/.env"

    if [ -e "$sample_env_path" ] && [ ! -e "$env_path" ]; then
      first_setup=true
      # Resolve before creating the file, so a read failure leaves no .env behind.
      if [[ "$service" == "backend" || "$service" == "workers" ]]; then
        internal_service_api_key=$(resolve_internal_service_api_key "$env_path")
      fi
      cp "$sample_env_path" "$env_path"

      # Add encryption secret for backend and platform-service.
      if [[ "$service" == "backend" || "$service" == "platform-service" ]]; then
        echo -e "$blue_text""Adding encryption secret to $service""$default_text"
        if [[ "$OSTYPE" == "darwin"* ]]; then
          sed -i '' "s/ENCRYPTION_KEY.*/ENCRYPTION_KEY=\"$ENCRYPTION_KEY\"/" "$env_path"
        else
          sed -i "s/ENCRYPTION_KEY.*/ENCRYPTION_KEY=\"$ENCRYPTION_KEY\"/" "$env_path"
        fi
      fi
      # Add the shared internal service key for backend and workers.
      if [[ "$service" == "backend" || "$service" == "workers" ]]; then
        echo -e "$blue_text""Adding internal service API key to $service""$default_text"
        # The key holds only [A-Za-z0-9._~+/=-], so it needs no sed escaping.
        if [[ "$OSTYPE" == "darwin"* ]]; then
          sed -i '' "s|^INTERNAL_SERVICE_API_KEY=.*|INTERNAL_SERVICE_API_KEY='$internal_service_api_key'|" "$env_path"
        else
          sed -i "s|^INTERNAL_SERVICE_API_KEY=.*|INTERNAL_SERVICE_API_KEY='$internal_service_api_key'|" "$env_path"
        fi
      fi
      # Add default auth and system admin credentials for backend.
      if [ "$service" == "backend" ]; then
        echo -e "$blue_text""Adding default auth and system admin credentials to $service""$default_text"
        if [[ "$OSTYPE" == "darwin"* ]]; then
          sed -i '' "s/DEFAULT_AUTH_USERNAME.*/DEFAULT_AUTH_USERNAME=\"$DEFAULT_AUTH_KEY\"/" "$env_path"
          sed -i '' "s/DEFAULT_AUTH_PASSWORD.*/DEFAULT_AUTH_PASSWORD=\"$DEFAULT_AUTH_KEY\"/" "$env_path"
          # sed -i '' "s/SYSTEM_ADMIN_USERNAME.*/SYSTEM_ADMIN_USERNAME=\"$DEFAULT_AUTH_KEY\"/" "$env_path"
          # sed -i '' "s/SYSTEM_ADMIN_PASSWORD.*/SYSTEM_ADMIN_PASSWORD=\"$DEFAULT_AUTH_KEY\"/" "$env_path"
        else
          sed -i "s/DEFAULT_AUTH_USERNAME.*/DEFAULT_AUTH_USERNAME=\"$DEFAULT_AUTH_KEY\"/" "$env_path"
          sed -i "s/DEFAULT_AUTH_PASSWORD.*/DEFAULT_AUTH_PASSWORD=\"$DEFAULT_AUTH_KEY\"/" "$env_path"
          # sed -i "s/SYSTEM_ADMIN_USERNAME.*/SYSTEM_ADMIN_USERNAME=\"$DEFAULT_AUTH_KEY\"/" "$env_path"
          # sed -i "s/SYSTEM_ADMIN_PASSWORD.*/SYSTEM_ADMIN_PASSWORD=\"$DEFAULT_AUTH_KEY\"/" "$env_path"
        fi
      fi
      echo -e "Created env for ""$blue_text""$service""$default_text" at ""$blue_text""$env_path""$default_text"."
    elif [ "$opt_only_env" = true ] || [ "$opt_update" = true ]; then
      python3 "$script_dir/docker/scripts/merge_env.py" "$sample_env_path" "$env_path"
      if [ $? -ne 0 ]; then
        exit 1
      fi
      echo -e "Merged env for ""$blue_text""$service""$default_text" at ""$blue_text""$env_path""$default_text"."
    fi
  done

  copy_or_merge_envs "$script_dir/docker/sample.essentials.env" "$script_dir/docker/essentials.env" "essential services"
  copy_or_merge_envs "$script_dir/docker/sample.env" "$script_dir/docker/.env" "docker compose"
  check_internal_service_api_keys


  if [ "$opt_only_env" = true ]; then
    echo -e "$green_text""Done.""$default_text" && exit 0
  fi
}

build_services() {
  pushd "$script_dir/docker" 1>/dev/null

  if [ "$opt_build_local" = true ]; then
    echo -e "$blue_text""Building""$default_text"" docker images ""$blue_text""$opt_version""$default_text"" locally."
    VERSION=$opt_version $docker_compose_cmd -f "$script_dir/docker/docker-compose.build.yaml" build || {
      echo -e "$red_text""Failed to build docker images.""$default_text"
      exit 1
    }
  elif [ "$first_setup" = true ] || [ "$opt_update" = true ]; then
    echo -e "$blue_text""Pulling""$default_text"" docker images tag ""$blue_text""$opt_version""$default_text""."
    # Try again on a slow network.
    VERSION=$opt_version $docker_compose_cmd -f "$script_dir/docker/docker-compose.yaml" pull ||
    VERSION=$opt_version $docker_compose_cmd -f "$script_dir/docker/docker-compose.yaml" pull || {
      echo -e "$red_text""Failed to pull docker images.""$default_text"
      echo -e "$red_text""Either version not found or docker is not running.""$default_text"
      echo -e "$red_text""Please check and try again.""$default_text"
      exit 1
    }
  fi

  popd 1>/dev/null

  if [ "$opt_only_pull" = true ]; then
    echo -e "$green_text""Done.""$default_text" && exit 0
  fi
}


# Compose appends a compose.override.yaml `ports:` entry to the base file's
# 127.0.0.1 one instead of replacing it. "3001:3001" there then publishes the
# same port on loopback and on all interfaces, and Docker refuses to start the
# container. Stop before `up` with the fix rather than leave it half started.
# No automated test covers this: there is no shell suite for this script. The
# detector was checked by hand against `docker compose config --format json`.
find_double_published_ports_py='
import json, sys
services = json.load(sys.stdin).get("services") or {}
for name, svc in sorted(services.items()):
    seen = {}
    for p in svc.get("ports") or []:
        port = str(p.get("published") or "")
        if port:
            seen.setdefault((port, p.get("protocol") or "tcp"), set()).add(p.get("host_ip") or "")
    for (port, proto), ips in sorted(seen.items()):
        if "127.0.0.1" in ips and ("" in ips or "0.0.0.0" in ips):
            print("%s %s/%s" % (name, port, proto))
'

check_override_ports() {
  local f override="" config clashes config_err
  for f in compose.override.yaml compose.override.yml docker-compose.override.yaml docker-compose.override.yml; do
    if [ -e "$f" ]; then override="$f"; break; fi
  done
  [ -n "$override" ] || return 0
  config_err=$(mktemp)
  if ! config=$(VERSION=$opt_version $docker_compose_cmd config --format json 2>"$config_err") ||
    ! clashes=$(printf '%s' "$config" | python3 -c "$find_double_published_ports_py"); then
    echo -e "$yellow_text""Could not check docker/$override for ports published twice: $(head -n1 "$config_err")""$default_text"
    rm -f "$config_err"
    echo -e "$yellow_text""If a container fails to start on a port, see \"Published ports are local-only\" in docker/README.md.""$default_text"
    return 0
  fi
  rm -f "$config_err"
  [ -n "$clashes" ] || return 0
  echo -e "$red_text""docker/$override publishes these ports on all interfaces as well as on 127.0.0.1:""$default_text"
  echo "$clashes" | sed 's/^/    /'
  echo -e "Docker cannot start a container with both. The base compose files now publish"
  echo -e "ports on 127.0.0.1 only. In docker/$override, delete those ports:"
  echo -e "entries, or write them as ""$blue_text""ports: !override""$default_text"" (see \"Published ports are"
  echo -e "local-only\" in docker/README.md), then run this script again."
  exit 1
}

run_services() {
  pushd "$script_dir/docker" 1>/dev/null

  # Show release notes on version update if applicable. Printed before the
  # start so a failed `up` cannot hide an ACTION the notes ask for, and never
  # fatal: the script exits non-zero for a non-semver version such as main.
  if [ "$opt_update" = true ]; then
    python3 "$script_dir/docker/scripts/release-notes/print_release_notes.py" "$current_version" "$target_branch" ||
      echo -e "$yellow_text""Could not show release notes; see docker/scripts/release-notes/release_notes.json.""$default_text"
  fi

  check_override_ports

  echo -e "$blue_text""Starting docker containers in detached mode""$default_text"
  # The runner service is no longer defined, so `up` would leave its old container running.
  docker rm -f unstract-runner >/dev/null 2>&1 || true
  VERSION=$opt_version $docker_compose_cmd up -d
  services_started=true

  if [ "$opt_update" = true ]; then
    echo ""
    if [[ "$opt_version" == "main" ]]; then
      echo -e "$green_text""Updated platform to latest main (unstable).""$default_text"
    else
      echo -e "$green_text""Updated platform to $opt_version version.""$default_text"
    fi
  fi
  echo -e "\nOnce the services are up, visit ""$blue_text""http://frontend.unstract.localhost""$default_text"" in your browser."
  echo -e "The async executor worker is included — Prompt Studio IDE runs are non-blocking."
  echo -e "\nSee logs with:"
  echo -e "    ""$blue_text""$docker_compose_cmd -f docker/docker-compose.yaml logs -f""$default_text"
  echo -e "Configure services by updating corresponding ""$yellow_text""<service>/.env""$default_text"" files."
  echo -e "Make sure to ""$yellow_text""restart""$default_text"" the services with:"
  echo -e "    ""$blue_text""$docker_compose_cmd -f docker/docker-compose.yaml up -d""$default_text"
  if [ "$first_setup" = true ]; then
    echo -e "\n###################### BACKUP ENCRYPTION KEY ######################"
    echo -e "Copy the value of ""$yellow_text""ENCRYPTION_KEY""$default_text"" in any of the following env files"
    echo -e "to a secure location:\n"
    echo -e "- ""$red_text""backend/.env""$default_text"
    echo -e "- ""$red_text""platform-service/.env""$default_text"
    echo -e "\nAdapter credentials are encrypted by the platform using this key."
    echo -e "Its loss or change will make all existing adapters inaccessible!"
    echo -e "###################################################################"
  fi

  popd 1>/dev/null
}


#
# Run Unstract platform - BEGIN
#
check_dependencies

opt_only_env=false
opt_only_pull=false
opt_build_local=false
opt_update=false
opt_verbose=false
opt_version="latest"

script_dir=$(dirname "$(readlink -f "$BASH_SOURCE")")
first_setup=false
internal_service_api_key_warning=""
services_started=false
trap 'repeat_internal_service_api_key_warning $?' EXIT
# Extract service names from docker compose file
services=($(VERSION=$opt_version $docker_compose_cmd -f "$script_dir/docker/docker-compose.build.yaml" config --services))
# Add workers manually for env setup
services+=("workers")
ignore_services=("worker-unified")
current_version=""
target_branch=""

display_banner
parse_args $*

do_git_pull
setup_env
build_services
run_services
#
# Run Unstract platform - END
#
