ARG GO_IMAGE=golang:1.23.12-bookworm
ARG RUST_IMAGE=rust:1.100-bookworm
ARG POSTGRES_IMAGE=postgres:16.4
ARG DOCKER_IMAGE=docker:27.5.1-cli

FROM ${GO_IMAGE} AS go-build
WORKDIR /src
COPY experiments/e002/go/ ./
RUN mkdir -p /out && go test -c -o /out/e002-go.test .

FROM ${RUST_IMAGE} AS rust-build
RUN apt-get update && apt-get install -y --no-install-recommends libssl-dev pkg-config && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY experiments/e002/ ./
WORKDIR /src/rust
RUN cargo test --locked --no-run
RUN mkdir -p /out/rust-tests \
    && find target/debug/deps -maxdepth 1 -type f -executable -name 'agent_native_e002_rust-*' -exec cp {} /out/rust-tests/ \; \
    && test -n "$(find /out/rust-tests -maxdepth 1 -type f -executable -print -quit)"

FROM ${DOCKER_IMAGE} AS docker-cli

FROM ${POSTGRES_IMAGE}
ARG SOURCE_SHA
ARG BUILD_TIME
ARG SOURCE_URL=https://github.com/mojtaba-arvin/agent-native
RUN test -n "${SOURCE_SHA}" && test "${#SOURCE_SHA}" -eq 40 \
    && apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl python3 util-linux libssl3 \
    && install -d -m 0755 /etc/apt/keyrings \
    && curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg -o /etc/apt/keyrings/githubcli-archive-keyring.gpg \
    && chmod go+r /etc/apt/keyrings/githubcli-archive-keyring.gpg \
    && echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" > /etc/apt/sources.list.d/github-cli.list \
    && apt-get update && apt-get install -y --no-install-recommends gh \
    && rm -rf /var/lib/apt/lists/*
LABEL org.opencontainers.image.source="${SOURCE_URL}" \
      org.opencontainers.image.revision="${SOURCE_SHA}" \
      org.opencontainers.image.created="${BUILD_TIME}" \
      org.opencontainers.image.title="Agent Native E-002 lifecycle acceptance" \
      org.opencontainers.image.description="Self-contained Go/Rust PostgreSQL lifecycle acceptance runner" \
      org.opencontainers.image.licenses="MIT"
COPY --from=docker-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=go-build /out/e002-go.test /opt/e002-lifecycle/e002-go.test
COPY --from=rust-build /out/rust-tests/ /opt/e002-lifecycle/rust-tests/
COPY experiments/e002/test_supervisor_lifecycle_parity.py /opt/e002-lifecycle/test_supervisor_lifecycle_parity.py
COPY experiments/e002/lifecycle-acceptance/runner.py /usr/local/bin/e002-lifecycle-runner.py
COPY experiments/e002/lifecycle-acceptance/runner.py /opt/e002-lifecycle/runner.py
COPY experiments/e002/lifecycle-acceptance/test_runner.py /opt/e002-lifecycle/test_runner.py
RUN printf '%s' "${SOURCE_SHA}" > /opt/e002-lifecycle/source-sha \
    && chmod 0755 /usr/local/bin/e002-lifecycle-runner.py \
    && test -x /usr/local/bin/docker \
    && command -v gh \
    && command -v psql \
    && python3 -m py_compile /usr/local/bin/e002-lifecycle-runner.py /opt/e002-lifecycle/test_supervisor_lifecycle_parity.py /opt/e002-lifecycle/test_runner.py
ENV E002_SOURCE_SHA=${SOURCE_SHA}
ENTRYPOINT ["python3", "/usr/local/bin/e002-lifecycle-runner.py"]
