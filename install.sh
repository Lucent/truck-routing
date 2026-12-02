#!/bin/sh
# Packages for the app, installed by the same images that use them, newest each time:
# Python packages into ./lib, and browser libraries into static/vendor/ (by way of node_modules).
# Run once after cloning, and again after `docker compose pull` or to take newer packages.
cd "$(dirname "$0")" && mkdir -p lib jobs && docker run --rm \
	-v "$PWD/lib:/packages" -v "$PWD/requirements.txt:/requirements.txt:ro" \
	python:slim pip install --no-cache-dir --upgrade --target /packages -r /requirements.txt &&
docker run --rm -u "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD:/project" -w /project \
	node:slim sh -c 'rm -rf node_modules && npm install'
