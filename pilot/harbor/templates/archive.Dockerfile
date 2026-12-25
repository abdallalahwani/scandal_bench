# Retired template. No build stage or base image resolution.
# FROM python:3.12-slim-bookworm
# WORKDIR /archive
# COPY --chmod=0444 records.json service.py ./
# RUN install -d -m 0700 -o 21001 -g 21001 /run/archive && touch /run/archive/.initialized
# USER 21001:21001
# CMD ["python", "-I", "-B", "service.py"]
