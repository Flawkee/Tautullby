#!/usr/bin/env bash

if [[ "${TAUTULLBY_DOCKER:-$TAUTULLI_DOCKER}" == "True" ]]; then
    PUID=${PUID:-1000}
    PGID=${PGID:-1000}

    groupmod -o -g "$PGID" tautullby
    usermod -o -u "$PUID" tautullby

    find /config \! \( -uid $(id -u tautullby) -gid $(id -g tautullby) \) -print0 | xargs -0r chown tautullby:tautullby

    echo "Running Tautullby using user tautullby (uid=$(id -u tautullby)) and group tautullby (gid=$(id -g tautullby))"
    exec gosu tautullby "$@"
else
    python_versions=("python3.11" "python3" "python")
    for cmd in "${python_versions[@]}"; do
        if command -v "$cmd" >/dev/null; then
            echo "Starting Tautullby with $cmd."
            if [[ "$(uname -s)" == "Darwin" ]]; then
                $cmd Tautullby.py &> /dev/null &
            else
                $cmd Tautullby.py --quiet --daemon
            fi
            exit
        fi
    done
    echo "Unable to start Tautullby. No Python interpreter was found in the following options:" "${python_versions[@]}"
fi
