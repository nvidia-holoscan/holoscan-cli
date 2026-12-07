# Security Policy: Holoscan CLI

## Reporting a Vulnerability

If you discover a potential security vulnerability, please **do not open a public issue.**

* Report via: [NVIDIA Vulnerability Disclosure Program](https://www.nvidia.com/en-us/security/) (preferred)
* E-Mail: [psirt@nvidia.com](mailto:psirt@nvidia.com)
  * We encourage you to use the following PGP key for secure email communication:
    [NVIDIA public PGP Key](https://www.nvidia.com/en-us/security/pgp-key)
* GitHub: Use the **Security** tab > **Report a vulnerability** to submit a report directly on this repository

Please include the following information:

* Product/project name and version/branch
* Type of vulnerability
* Step-by-step reproduction instructions
* Proof-of-concept code (if available)
* Impact assessment

NVIDIA's PSIRT team will acknowledge receipt, validate severity, develop fixes, and publish security bulletins as appropriate.

## Security Architecture & Context

Holoscan CLI (`holoscan`, PyPI package `holoscan-cli`) is a **CLI Tool** for creating, building, running, testing, and packaging Holoscan Modules and applications. It runs Docker, CMake/CTest, and `bash` commands on the host, and during host setup it can run package-management steps through `sudo`. Its primary security responsibility is to keep those operations within the scope the user asked for, and to avoid interpreting command-line values or project metadata as shell code.

Trust boundaries:

* **Trusted:** the user who invokes the CLI, their shell environment, and the CLI's own code.
* **Trusted when built or run:** project content (`pyproject.toml` `[tool.holoscan]` settings, CMake files, CTest scripts, Dockerfiles, extra scripts). Building, testing, or running a project executes this content.
* **Untrusted input:** command-line arguments and project metadata are parsed and passed to shell and Docker commands, so they are treated as data that must be quoted.
* **External:** Docker images, NVIDIA and Kitware package sources, and the NGC CLI archive, fetched over HTTPS during setup.

Key interfaces: command-line flags (`build`, `run`, `test`, `install`, `package`, `setup`, `create`), environment variables (`HOLOSCAN_*`), TOML and JSON project metadata, the Docker daemon and container images, and temporary files under the system temp directory.

### Threat Model

1. **Shell injection through test command values:** `holoscan test` builds a CTest command string that runs via `bash -c`. Values from `--ctest-options`, `--cmake-options`, `--site-name`, `--cdash-url`, `--platform-name`, `--ctest-script`, the project name, and the image tag are quoted before they are added to that string, so shell metacharacters are passed to CTest as literal text. A regression here would let a wrapper script or CI variable that forwards untrusted values run arbitrary commands on the host or in the container.
2. **Host and container access from development containers:** `holoscan run` and `holoscan test` containers run with host networking (`--net host`), the host IPC namespace (`--ipc=host`), `CAP_SYS_PTRACE`, unlimited memlock, the host `/dev` tree, and detected audio, video, and InfiniBand devices (`get_basic_args`, `get_gpu_runtime_args`, `ucx_args`, and `get_device_mounts` in `src/holoscan_cli/container/core.py`). Code running inside such a container can reach host network services and devices.
3. **Privilege escalation during host setup:** `holoscan setup` helpers in `src/holoscan_cli/utils/host_setup.py` add apt sources and keyrings and install packages through `sudo` (elevation is handled in `src/holoscan_cli/utils/io.py`). Setup downloads (the Kitware apt key and the NGC CLI archive) rely on HTTPS and upstream publisher integrity; a tampered download would run its content with root privileges.
4. **Arbitrary code execution from project content:** Building, testing, or running a project executes its CMake, CTest, Dockerfile, and extra-script content without sandboxing. A malicious project or dependency can run code with the user's privileges, and with Docker access when run in a container.
5. **Predictable temporary file names:** The container runtime writes a CID file named `holohub-container-<pid>.cid` in the system temp directory (`src/holoscan_cli/container/core.py`). On a shared host, a local user could pre-create or symlink that path to influence files written by the CLI.

### Accepted Risks

* **Development container runtime options (threat 2):** Host networking, the host IPC namespace, `CAP_SYS_PTRACE`, unlimited memlock, and host device mounts are used because UCX/RDMA networking and GPU debugging require them in Holoscan application development. The containers are a development convenience and are not an isolation boundary for untrusted code. *Accepted (2026-12-07): these options are needed for Holoscan application development. The CLI runs on the developer's own machine under their control. Revisit if the CLI is used to run untrusted images or on shared hosts, or if these options become defaults for non-development use.*

### Critical Security Assumptions

* **Single trusted user:** The CLI is a local developer tool, not a service. It does not authenticate callers, and it assumes the person invoking it controls the command-line flags, environment variables, and project files.
* **Projects are trusted code:** Building, testing, or running a project runs its build and test code without sandboxing. Users should only build or test projects they trust.
* **Docker enforces container isolation:** The CLI assumes the Docker daemon enforces container isolation and that the images it runs (base images, `--img`, `docker-build-args`) are trusted. It does not verify image signatures.
* **Host OS enforces privilege separation:** The CLI assumes `sudo` policy and the host OS control root access. It does not check whether elevated operations are authorized.
* **Upstream sources are authentic:** Setup downloads from NVIDIA, Kitware, and NGC rely on TLS transport and the integrity of the upstream publishers.
* **Non-shared temp directory:** The CLI assumes the system temp directory is not writable by other untrusted local users.
