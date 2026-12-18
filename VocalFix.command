#!/bin/zsh
# Double-click to start VocalFix. It opens in your browser; close this window to stop it.
cd "$(dirname "$0")"
exec .venv/bin/python -m vocalfix.app
