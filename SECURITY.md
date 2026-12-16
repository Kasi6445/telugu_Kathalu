# Secure generation and publication

Generate stories normally with `python generate.py`. New drafts receive a passing
validation record tied to their exact content. Validator outages and malformed
responses block generation. Promotion rejects missing, failed or outdated records.

Older drafts remain pending until reviewed and validated. To validate one with the
configured Google model, run `python scripts/validate_draft.py YYYYMMDD_HHMMSS`.
This makes paid API calls. To inspect pending status without API calls or changes,
run `python scripts/promote_pending.py --check-only`.

`python promote.py YYYYMMDD_HHMMSS` promotes one validated draft.
`python scripts/promote_pending.py` promotes validated pending drafts and retains
unvalidated ones. Validation is a publishing gate, not a cryptographic signature
against someone who already has repository write permission.

## Public deployment

Configure Cloudflare Pages:

- Build command: `python scripts/build_public.py`
- Build output directory: `public`
- Root directory: the repository root

The build uses only Python's standard library; it does not generate stories or
make API calls. It copies approved website files, generated pages and sanitized
published story JSON. Drafts, credentials, tokens, prompts, logs, research and
source tooling are excluded. Keep the root `functions` directory: it includes the
legacy redirect and a public-route allowlist that rejects private paths.

The middleware protects every route, including static requests. These requests
therefore use Pages Functions quota. Ensure the project's limit behavior fails
closed rather than falling back to unfiltered root assets. The dedicated `public`
output remains the primary protection even if Functions are unavailable. Do not
assume route protection is a substitute for selecting `public` as the output.

After deployment, confirm private paths such as `/README.md`, `/lib/config.py`,
`/drafts/`, `/.env`, and OAuth filenames return 404; verify normal story playback,
category links, the sitemap, and security headers. Never print secret responses.

The current CSP retains `unsafe-inline` for existing inline UI scripts and event
handlers. It restricts resource origins, objects, framing, forms and base URLs.
HTML escaping and media URL validation prevent the known story-data injection;
removing inline scripts and handlers is a separate stricter-CSP migration.

## Credentials and dependencies

Keep `.env` and OAuth credentials untracked. Desktop OAuth client configurations
and refresh tokens must never enter public output. Set `YOUTUBE_CLIENT_SECRETS`
to the intended OAuth configuration file. New YouTube tokens default to
`%LOCALAPPDATA%\TeluguKathalu\youtube_token.json`; `YOUTUBE_TOKEN_FILE` can override
this. Existing credential files have not been moved or revoked automatically.

Install the reviewed dependency set with
`python -m pip install --require-hashes -r requirements.lock` in an isolated
environment. The lock was resolved for Python 3.12 and includes artifact hashes.
The requirements source remains `requirements.txt`; regenerate and audit the lock
when changing versions. A local `.security-venv` has been created with the reviewed dependencies, and
VS Code defaults to its interpreter. Select that interpreter for existing VS Code
sessions and restart old terminals. Existing global environments remain separate.
Workflows install this lock.

Run offline checks with `python -m pytest --rootdir . --confcutdir . tests -q` and
`node tests/security_js_tests.cjs`. Tests do not invoke paid generation services.

Cloudflare dashboard configuration, GitHub branch protection, R2 credential
permissions, and Google Cloud IAM must be verified separately. Revoke any key or
refresh token with confirmed exposure; an ignored filename does not revoke a key.
