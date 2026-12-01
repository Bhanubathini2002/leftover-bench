# Security Policy

## Supported versions

| Version | Supported |
| ------- | --------- |
| 0.1.x   | ✅        |

## Reporting a vulnerability

**Please do not open public issues for security problems.** Use GitHub's private vulnerability reporting
(**Security → Report a vulnerability** on this repository). We aim to acknowledge reports within 72 hours and to
ship a fix or mitigation for confirmed high-severity issues within 14 days. We're happy to credit reporters.

Especially in scope: ways to earn credit without doing real work (canary evasion, token-count inflation, replaying
submissions), ledger tampering, API-key leakage, and escapes from the code-grading subprocess.

## How leftover-bench handles secrets

- **Provider API keys never leave your machine.** `~/.leftover-bench/config.json` stores only the *name* of the
  environment variable (e.g. `OPENAI_API_KEY`), never the key. Keys are sent only to the provider you configured.
- **Coordinator API keys** (`lb_...`) are shown once at registration; the server stores only their SHA-256 hash.
  The CLI writes your key to the config file with `0600` permissions on POSIX.
- Never commit `.env` (it is git-ignored); use `.env.example` as the template.

## Code-execution sandboxing (`code-synthesis`)

Model-generated code is executed **on the coordinator** to grade it. v0.1 uses *process-level* isolation:
a separate `python -I` interpreter in a temporary directory, a scrubbed environment (no API keys), a wall-clock
timeout and POSIX `rlimit`s (CPU, memory, file size).

**This is not a security boundary against hostile code.** If you run a public coordinator:

1. Run it in a container (see `Dockerfile` - non-root user, only `/data` writable), ideally with
   `--network none` for grader workers, read-only root FS, and seccomp/gVisor.
2. Track the roadmap issue *"Container/Docker sandbox isolation for code-synthesis"*.

## Anti-gaming notes for operators

- The bundled `canary-suite` is public, so a determined cheater can memorise it. Production coordinators should
  load a **private canary pack** via `LEFTOVER_BENCH_SUITES=/path/to/private-suites` and rotate it.
- Credited token counts are capped server-side; costs are recomputed from the coordinator's pricing table, never
  taken from the client.
