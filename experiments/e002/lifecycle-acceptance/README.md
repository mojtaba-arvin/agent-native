# E-002 physical lifecycle acceptance

This image runs the actual Go and Rust PostgreSQL supervisor lifecycle tests from the source revision baked into the image. It starts PostgreSQL inside the same container; the physical host does not need a Docker socket, a second image, a source checkout, a compiler, or package installation.

## CI contract

The `e002-lifecycle-image.yml` workflow:
- runs the Go and Rust test suites;
- builds the final acceptance image;
- executes the final image, including both PostgreSQL lifecycle tests and the Go/Rust trace-parity checker;
- publishes the image only after validation on `research/reboot-core`;
- records an immutable digest and GitHub artifact provenance in a source-SHA release asset.

The image targets Linux amd64. Build-time dependencies are installed while building the image; no package installation occurs after pull.

## Physical run

After the workflow publishes the image, open the GitHub release named `e002-lifecycle-image-<source-sha>` and copy the exact `image_ref` value from `image-lock.json`. Use a fine-grained GitHub token with repository Contents: write permission to upload the evidence release. Do not paste the token into chat or a shell command history.

```bash
read -rsp "GitHub token (repository Contents: write): " GH_TOKEN; echo
IMAGE_REF='ghcr.io/mojtaba-arvin/agent-native-e002-lifecycle@sha256:REPLACE_WITH_PUBLISHED_DIGEST'
docker pull "$IMAGE_REF" &&
docker run --rm -e GH_TOKEN -e E002_IMAGE_REF="$IMAGE_REF" "$IMAGE_REF"
status=$?
unset GH_TOKEN
exit "$status"
```

The runner verifies the baked source SHA, finds the successful image workflow for that exact SHA, verifies the GitHub artifact attestation, runs both PostgreSQL lifecycle tests, checks semantic trace parity, and uploads a checksummed evidence archive as a GitHub Release asset. The token is not written into the archive or printed in logs.

A successful CI run is not physical-host acceptance. Physical acceptance is complete only after the user runs the published digest on the target host and the evidence release asset is verified.
