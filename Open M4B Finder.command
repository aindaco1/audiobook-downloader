#!/bin/sh
export PATH="/opt/homebrew/opt/python@3.14/libexec/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
exec "$(dirname "$0")/m4b" "$@"
