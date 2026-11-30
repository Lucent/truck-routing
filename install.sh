#!/bin/sh
# Python packages for the app, into ./lib, installed by the same image the app runs in.
# Run once after cloning, and again after `docker compose pull` or to take newer packages.
cd "$(dirname "$0")" && mkdir -p lib jobs && docker run --rm \
	-v "$PWD/lib:/packages" -v "$PWD/requirements.txt:/requirements.txt:ro" \
	python:slim pip install --no-cache-dir --upgrade --target /packages -r /requirements.txt
