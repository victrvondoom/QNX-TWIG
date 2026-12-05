# TWIG for judges on any OS: the scorecard and the live console, no setup.
#
#   docker build -t twig .        (or use the published image: ghcr.io/victrvondoom/qnx-twig)
#   docker run --rm -v "$PWD/results:/twig/results" twig                      # scorecard -> results/judge/SCORECARD.md
#   docker run --rm -it -p 127.0.0.1:8765:8765 twig console                   # console at http://localhost:8765/
#
# Inside the image the target runs on target/sim, the Linux emulation of QNX
# message passing: a SIMULATION, labelled as such in every result. Real QNX
# needs the licensed QNX SDP and hardware, which no image can carry; the
# scorecard marks that row BLOCKED and names the command to run on QNX.
# No browser in the image (it would triple its size): the scorecard marks the
# browser row SKIPPED here; CI runs it on every push.
FROM python:3.12-slim-bookworm
LABEL org.opencontainers.image.source="https://github.com/victrvondoom/QNX-TWIG" \
      org.opencontainers.image.description="TWIG judge image: one-command scorecard and live console. linux-sim SIMULATION of QNX IPC, not QNX." \
      org.opencontainers.image.licenses="Apache-2.0"

# Behind a TLS-inspecting proxy, hand its CA to pip for this one step (nothing is kept in the image):
#   docker build --secret id=ca,src=/path/to/proxy-ca.pem -t twig .
RUN --mount=type=secret,id=ca,required=false \
    apt-get update \
 && apt-get install -y --no-install-recommends gcc libc6-dev make git \
 && rm -rf /var/lib/apt/lists/* \
 && if [ -s /run/secrets/ca ]; then export PIP_CERT=/run/secrets/ca; fi \
 && pip install --no-cache-dir "pytest==8.*" \
 && useradd --create-home --uid 10001 judge

WORKDIR /twig
COPY --chown=judge:judge . .
# the scorecard reports the commit; a copy without .git reports "unknown"
RUN git config --system --add safe.directory /twig \
 && mkdir -p /twig/results && chown judge:judge /twig /twig/results

USER judge
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
EXPOSE 8765
ENTRYPOINT ["sh", "scripts/docker-entry.sh"]
CMD ["judge"]
