# OWASP ZAP baseline scan — Gantt P11, DECISIONS D-056

`make zap` runs the passive **baseline** scan (`zaproxy/zap-stable`, `zap-baseline.py`) against the
local stack and the OpenAPI-driven API scan against `backend/openapi.json`. Reports go to `runs/zap/`.

```bash
make up                      # or make up-prod
make zap                     # TARGET=http://host.docker.internal:8080 by default
```

- Local or staging only: ZAP sends many requests; do not point it at the free-tier hosts.
- `rules.tsv` lists the only relaxed rules, each with its reason. Everything else fails the run.
- The image is about 1.5 GB, so CI does not run it; results are attached to the P11 gate by hand.
- No result is claimed in `SECURITY.md` until a report exists in `runs/zap/`.
