# Small SMB client used by nas_copy.sh, so the host needs no extra packages or root.
FROM python:3.13-slim
RUN sed -i "s,http://,https://,g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update -qq && apt-get install -y -qq --no-install-recommends smbclient \
    && rm -rf /var/lib/apt/lists/*
