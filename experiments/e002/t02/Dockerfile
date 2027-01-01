# T02 self-contained Linux amd64 acceptance image.
# CI resolves all builder/runtime tags to immutable OCI digests before build.
ARG GO_BUILDER_IMAGE=golang:1.23.12-bookworm@sha256:167053a2bb901972bf2c1611f8f52c44d5fe7e762e5cab213708d82c421614db
ARG RUST_BUILDER_IMAGE=rust:1.100.0-bookworm@sha256:75d26c23c24cc6ea1cdabf0714a6bff8fd7bf3248716043fd7ae86dac7f41b94
ARG POSTGRES_RUNTIME_IMAGE=postgres:16.4-bookworm@sha256:e62fbf9d3e2b49816a32c400ed2dba83e3b361e6833e624024309c35d334b412

FROM ${GO_BUILDER_IMAGE} AS go-build
WORKDIR /src
COPY experiments/e002/go ./experiments/e002/go
COPY experiments/e002/t02/openloop ./experiments/e002/t02/openloop
RUN cd experiments/e002/t02/openloop && GO111MODULE=off CGO_ENABLED=0 go test -count=1 ./...
RUN cd experiments/e002/go && CGO_ENABLED=0 go build -trimpath -buildvcs=false -o /out/agent-native-e002-go .
RUN cd experiments/e002/go && CGO_ENABLED=0 go build -tags e002test -trimpath -buildvcs=false -o /out/agent-native-e002-go-test .
RUN cd experiments/e002/t02/openloop && GO111MODULE=off CGO_ENABLED=0 go build -trimpath -buildvcs=false -o /out/t02-openloop .

FROM ${RUST_BUILDER_IMAGE} AS rust-build
WORKDIR /src
COPY experiments/e002/rust ./experiments/e002/rust
RUN cargo build --release --locked --manifest-path experiments/e002/rust/Cargo.toml
RUN install -D experiments/e002/rust/target/release/agent-native-e002-rust /out/agent-native-e002-rust
RUN cargo build --release --locked --features e002test --manifest-path experiments/e002/rust/Cargo.toml --target-dir /src/experiments/e002/rust/target-e002test
RUN install -D experiments/e002/rust/target-e002test/release/agent-native-e002-rust /out/agent-native-e002-rust-test

FROM ${POSTGRES_RUNTIME_IMAGE} AS runtime
USER root
ARG GO_BUILDER_IMAGE
ARG RUST_BUILDER_IMAGE
ARG POSTGRES_RUNTIME_IMAGE
ARG SOURCE_SHA
ARG ACCEPTED_INTEGRATION_SHA=1c6d3734eebed800ce95b023a512923ba6281e2e
ARG ACCEPTED_RUST_SHA=d84302138b1ac4fce2d971d2ea8a673d2432605e
ARG ACCEPTED_GO_SHA=1a9a41af5e55ba960329ed9cd5635024bf1f23b7
LABEL org.opencontainers.image.title="Agent Native T02 controlled-host runner" \
      org.opencontainers.image.description="Self-contained authenticated Rust/Go open-loop T02 runner" \
      org.opencontainers.image.source="https://github.com/mojtaba-arvin/agent-native" \
      org.opencontainers.image.revision="${SOURCE_SHA}" \
      org.opencontainers.image.licenses="MIT"
WORKDIR /opt/t02
RUN test -n "${SOURCE_SHA}" && echo "${SOURCE_SHA}" | grep -Eq '^[0-9a-f]{40}$' \
 && echo "${ACCEPTED_INTEGRATION_SHA}" | grep -Eq '^[0-9a-f]{40}$' \
 && echo "${ACCEPTED_RUST_SHA}" | grep -Eq '^[0-9a-f]{40}$' \
 && echo "${ACCEPTED_GO_SHA}" | grep -Eq '^[0-9a-f]{40}$' \
 && apt-get update && apt-get install -y --no-install-recommends python3 python3-venv \
 && rm -rf /var/lib/apt/lists/* \
 && python3 -m venv /opt/t02/venv \
 && /opt/t02/venv/bin/pip install --no-cache-dir 'psycopg[binary]==3.2.9'
COPY experiments/e002/t02/runner.py /opt/t02/experiments/e002/t02/runner.py
COPY experiments/e002/t02/worker_token.py /opt/t02/experiments/e002/t02/worker_token.py
COPY experiments/e002/t02/gate5_go.py /opt/t02/experiments/e002/t02/gate5_go.py
COPY experiments/e002/t02/calibrate-loadgen.py /opt/t02/experiments/e002/t02/calibrate-loadgen.py
COPY experiments/e002/t02/host-probe.py /opt/t02/experiments/e002/t02/host-probe.py
COPY experiments/e002/t02/prepare-preregistration.py /opt/t02/experiments/e002/t02/prepare-preregistration.py
COPY experiments/e002/t02/preregistration.py /opt/t02/experiments/e002/t02/preregistration.py
COPY experiments/e002/t02/failure_assertions.py /opt/t02/experiments/e002/t02/failure_assertions.py
COPY experiments/e002/t02/failure_assertion_executor.py /opt/t02/experiments/e002/t02/failure_assertion_executor.py
COPY experiments/e002/t02/failure-assertions.json /opt/t02/experiments/e002/t02/failure-assertions.json
COPY experiments/e002/t16/tokens.py /opt/t02/experiments/e002/t16/tokens.py
COPY experiments/e002/v01_conformance.py /opt/t02/experiments/e002/v01_conformance.py
COPY experiments/e002/v01_workload.py /opt/t02/experiments/e002/v01_workload.py
COPY experiments/e002/v01-rust-go-control-plane.json /opt/t02/experiments/e002/v01-rust-go-control-plane.json
COPY --from=go-build /out/agent-native-e002-go /opt/t02/bin/agent-native-e002-go
COPY --from=go-build /out/agent-native-e002-go-test /opt/t02/bin/agent-native-e002-go-test
COPY --from=go-build /out/t02-openloop /opt/t02/bin/t02-openloop
COPY --from=rust-build /out/agent-native-e002-rust /opt/t02/bin/agent-native-e002-rust
COPY --from=rust-build /out/agent-native-e002-rust-test /opt/t02/bin/agent-native-e002-rust-test
COPY experiments/e002/t02/t02-entrypoint.sh /opt/t02/bin/t02-entrypoint
RUN chmod 0555 /opt/t02/bin/agent-native-e002-go /opt/t02/bin/agent-native-e002-go-test /opt/t02/bin/t02-openloop \
    /opt/t02/bin/agent-native-e002-rust /opt/t02/bin/agent-native-e002-rust-test /opt/t02/bin/t02-entrypoint \
 && printf '{"schema_version":1,"source_sha":"%s","accepted_integration_sha":"%s","accepted_rust_sha":"%s","accepted_go_sha":"%s","platform":"linux/amd64","base_images":{"go":"%s","rust":"%s","postgres":"%s"}}\n' \
    "${SOURCE_SHA}" "${ACCEPTED_INTEGRATION_SHA}" "${ACCEPTED_RUST_SHA}" "${ACCEPTED_GO_SHA}" "${GO_BUILDER_IMAGE}" "${RUST_BUILDER_IMAGE}" "${POSTGRES_RUNTIME_IMAGE}" > /opt/t02/source.json \
 && chmod 0444 /opt/t02/source.json
ENV PATH="/opt/t02/venv/bin:$PATH"
ENV PYTHONPATH=/opt/t02/experiments/e002:/opt/t02/experiments/e002/t16:/opt/t02/experiments/e002/t02
ENTRYPOINT ["/opt/t02/bin/t02-entrypoint"]
CMD ["help"]
