# E-002 physical lifecycle acceptance

This image runs the actual Go and Rust PostgreSQL supervisor lifecycle tests from the source revision baked into the image. It starts PostgreSQL inside the same container; the physical host does not need a Docker socket, a second image, a source checkout, a compiler, or package installation.

## CI contract

The `e002-lifecycle-image.yml` workflow:
- runs the Go and Rust test suites;
- builds the final acceptance image;
- executes the final image, including both PostgreSQL lifecycle tests and the Go/Rust trace-parity checker;
- publishes the image only after validation on `research/reboot-core`;
- records an immutable digest, SBOM, and GitHub artifact provenance in a source-SHA release asset.

The image targets Linux amd64. Build-time dependencies are installed while building the image; no package installation occurs after pull. The GHCR package is private, so the physical runner authenticates before pulling it.

## Physical run (no checkout required)

1. Open the GitHub release named `e002-lifecycle-image-<source-sha>`.
2. Copy the exact `image_ref` value from its `image-lock.json`. Do not replace it with a mutable tag.
3. Create a GitHub **classic personal access token** with `read:packages` and `public_repo` scopes. The package owner must grant your account access to the private GHCR package. The `public_repo` scope also lets this runner create the evidence release in this public repository.
4. Run the launcher below on the Linux amd64 host with Docker already installed and running. It prompts for the PAT without echoing it; alternatively, provide `GH_TOKEN` through a secure secret manager. Never put the token in command history or paste it into chat.

```bash
IMAGE_REF='ghcr.io/mojtaba-arvin/agent-native-e002-lifecycle@sha256:REPLACE_WITH_PUBLISHED_DIGEST'
export GHCR_USERNAME='YOUR_GITHUB_USERNAME'
curl -fsSL 'https://raw.githubusercontent.com/mojtaba-arvin/agent-native/research/reboot-core/scripts/physical-acceptance/run-ghcr-acceptance.sh' |
  bash -s -- "$IMAGE_REF"
unset GHCR_USERNAME
```

The launcher is generic and reusable. It accepts any immutable `ghcr.io/...@sha256:...` reference. Configure `DOCKER_PLATFORM` (default `linux/amd64`), `TOKEN_ENV` (default `GH_TOKEN`), and `IMAGE_REF_ENV` (default `E002_IMAGE_REF`) when a future acceptance image uses different settings. It requires only Bash and the Docker CLI on the host; it does not install packages, clone source, build an image, or pull secondary images. Pin the launcher URL to a reviewed commit SHA instead of the branch URL when a fixed launcher revision is required.

The image runner verifies the baked source SHA, finds the successful image workflow for that exact SHA, verifies the GitHub artifact attestation, runs both PostgreSQL lifecycle tests, checks semantic trace parity, and uploads a checksummed evidence archive as a GitHub Release asset. The token is not written into the archive or printed in logs. Docker necessarily exposes container environment variables to users with sufficient host-level Docker privileges; run this only on a trusted host.

A successful CI run is not physical-host acceptance. Physical acceptance is complete only after the target host runs the published digest and the evidence release asset is uploaded and verified.


## Launcher regression coverage

The path-aware Agent Native CI suite `physical-acceptance-launcher` runs the mocked-Docker contract test whenever `scripts/physical-acceptance/**` changes. It verifies immutable image references, stdin-only registry authentication, redaction of the token from Docker arguments/output, and registry logout on both successful and failing container runs. This CI test does not execute a physical-host acceptance run or establish host capacity evidence.
