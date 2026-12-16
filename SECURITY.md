# Security policy

## Reporting a vulnerability

Please report vulnerabilities through GitHub private vulnerability reporting on this repository
(Security tab, "Report a vulnerability"). Do not open a public issue for security problems.
Include the TokenLens version, the command you ran and, if possible, a synthetic trace that
reproduces the problem. Never include real session logs or credentials.

## Scope

TokenLens reads local trace files and writes reports. Issues of interest include: reading files
outside the inputs a user named, following symbolic links out of a session folder, reading
OpenCode credential tables, leaking secrets or message text into metadata-only reports, writing
outside the requested output paths, and crashes or excessive resource use on hostile input.

## Design summary

See `docs/security/threat-model.md` for assets, trust boundaries and which controls are enforced
in code versus dependent on agent behaviour.
