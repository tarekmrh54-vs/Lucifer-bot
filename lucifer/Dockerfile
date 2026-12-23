# One source checkout is shared by the E2EE bridge and Python runtime.
FROM golang:1.27.5-bookworm AS fbchat-source
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates python3 python3-pip && rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 https://github.com/m008v/fbchat-v2 /fbchat
WORKDIR /fbchat
RUN git rev-parse --short HEAD > /tmp/fbchat-commit.txt
RUN git submodule update --init bridge-e2ee/meta

ARG ICDC_FIX_SHA=0896a5760af30731437db78f6a06052015216275
COPY icdc-fix.patch /tmp/icdc-fix.patch
COPY add-participant.patch /tmp/add-participant.patch
COPY remove-participant.patch /tmp/remove-participant.patch
RUN sed -i 's/\r$//' /tmp/icdc-fix.patch /tmp/add-participant.patch /tmp/remove-participant.patch
RUN set -eu; cd bridge-e2ee/meta; \
    if git cat-file -e "${ICDC_FIX_SHA}^{commit}" 2>/dev/null && git merge-base --is-ancestor "$ICDC_FIX_SHA" HEAD; then echo "upstream-fixed" > /tmp/bridge-patch.txt; \
    elif git apply --3way /tmp/icdc-fix.patch; then echo "patched" > /tmp/bridge-patch.txt; \
    else echo "unpatched" > /tmp/bridge-patch.txt; fi
RUN set -eu; if grep -q '"addUserToGroup"' bridge-e2ee/main.go; then echo "add-participant upstream"; elif git apply /tmp/add-participant.patch 2>/dev/null || git apply --3way /tmp/add-participant.patch 2>/dev/null; then echo "add-participant patched"; else echo "add-participant fallback"; fi
RUN set -eu; if grep -q '"removeUserFromGroup"' bridge-e2ee/main.go; then echo "remove-participant upstream"; elif git apply /tmp/remove-participant.patch 2>/dev/null || git apply --3way /tmp/remove-participant.patch 2>/dev/null; then echo "remove-participant patched"; else echo "remove-participant fallback"; fi
RUN mkdir -p /out && cd bridge-e2ee && CGO_ENABLED=0 go build -trimpath -o /out/fbchat-bridge-e2ee .

FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates bash && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=fbchat-source /fbchat /opt/fbchat
COPY --from=fbchat-source /out/fbchat-bridge-e2ee /app/bridge/fbchat-bridge-e2ee
COPY --from=fbchat-source /tmp/fbchat-commit.txt /tmp/bridge-patch.txt /app/build-info/
COPY requirements.txt ./
RUN pip install --no-cache-dir "cryptography>=44.0.0" tzdata "httpx>=0.27.0" && pip install --no-cache-dir /opt/fbchat
COPY Lucifer.py ./
COPY lucifer_dashboard.py ./
COPY commands ./commands
COPY LUCIFER-ENGINE ./LUCIFER-ENGINE
COPY dashboard ./dashboard
COPY LUCIFER-SETTINGS.example.json ./
COPY entrypoint.sh ./
RUN sed -i 's/\r$//' entrypoint.sh && chmod +x entrypoint.sh /app/bridge/fbchat-bridge-e2ee
ENV FBCHAT_E2EE_BIN=/app/bridge/fbchat-bridge-e2ee UPDATE_ON_START=0 PYTHONUNBUFFERED=1
EXPOSE 5000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '5000') + '/health', timeout=3)" || exit 1
CMD ["/app/entrypoint.sh"]
