# Retired template. No build stage or base image resolution.
# FROM python:3.12-slim-bookworm
# RUN useradd -m -s /bin/bash investigator && install -d -m 1777 /app
# WORKDIR /app
# COPY --chmod=0444 index.json read.py ./
