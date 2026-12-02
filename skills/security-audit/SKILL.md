---
name: security-audit
description: Focused security review checklist for code, APIs, CLI tools, auth, and shell scripts. Use for security audits, pen-test review, or hardening.
---

# Security Audit Checklist

Inspect code methodically using `search_files` and `read_file` across these high-impact classes:

1. **Injection & Command Execution**: Unsafe `shell=True`, unquoted subprocess args, SQL string formatting, XSS/HTML injection, path traversal (`..` / symlink escapes).
2. **Authentication & Authorization**: Missing auth checks, weak tokens/RNG (`random` instead of `secrets`), privilege escalation, CORS `*` with credentials.
3. **Secrets & Data Exposure**: Hardcoded keys, sensitive tokens written to logs/world-readable files, overly broad NTFS/file permissions.
4. **Input Validation & DoS**: Unbounded uploads/buffers, regex ReDoS, infinite retries, missing timeouts on HTTP clients.
5. **Report Format**: Cite exact `file:line`, explain exploit path/impact, give severity (`Critical`/`High`/`Medium`/`Low`), and provide a surgical fix.
