# n8n Issue Triage Workflow

`issue-triage.json` is a portable n8n workflow export for triaging newly opened GitHub issues.

## Flow

The workflow follows the webhook and HTTP API integration pattern:

`GitHub webhook → validate event → atomically claim delivery and payload in Redis → classify with AI → normalize result → apply labels → post comment → mark complete → acknowledge`

Correctly signed events from the allowed repository that are not newly opened issues (GitHub's `ping` included) are acknowledged with HTTP `202` and do not create side effects. Anything unsigned, wrongly signed, from another repository or not valid JSON stops the workflow with an error instead, so GitHub records a failed delivery.

## Import and configure

1. Import `issue-triage.json` into n8n.
2. Set the following environment variables in the n8n runtime:
   - `OPENAI_API_KEY`: API key allowed to call the OpenAI-compatible chat completions endpoint.
   - `GITHUB_TOKEN`: fine-grained GitHub token with **Issues: Read and write** permission for the target repository.
   - `GITHUB_WEBHOOK_SECRET`: the GitHub webhook's secret. Without it every event is refused.
   - `GITHUB_REPOSITORY`: exact `owner/name` repository accepted by the workflow.
   - `NODE_FUNCTION_ALLOW_BUILTIN=crypto`: lets the Code node compute the signature.
   - `OPENAI_TRIAGE_MODEL` (optional): model name; defaults to `gpt-4o-mini`.
3. Create an n8n Redis credential for the same Redis instance used by the n8n deployment and assign it to the three Redis nodes (`Claim Payload`, `Mark Payload Complete`, and `Refresh Payload Complete`).
4. Configure a GitHub repository webhook:
   - Payload URL: the n8n production webhook URL for `/webhook/github-issue-triage`.
   - Content type: `application/json`.
   - Event: **Issues**; the workflow itself filters to `opened` events.
   - Secret: the same value as `GITHUB_WEBHOOK_SECRET`. The workflow verifies `X-Hub-Signature-256` over the raw body and refuses unsigned events or repository mismatches. Set `GITHUB_REPOSITORY=beer-sakthai/Sak` for this repository.
5. Ensure the repository already has the labels used by the workflow, or allow GitHub to create them as needed: `bug`, `feature`, `documentation`, `question`, `security`, `priority:high`, `priority:critical`, and `needs-triage`.
6. Review the AI prompt and comment text, then activate the workflow only after testing with a test repository or a safe issue.

## Security and operational notes

The issue title and body are treated as untrusted text. The classifier prompt explicitly instructs the model not to follow instructions embedded in issue content, and the normalization step allowlists categories, priorities, and labels before making GitHub writes. Posted comments include a payload fingerprint; retries reconcile recent comments before posting again.

The workflow is intentionally inactive in the export. Test the webhook response and inspect executions before activation. The label and comment nodes have real external side effects, so use a test repository or disable those nodes during dry runs.

Redis atomically increments one key derived from the authenticated payload signature. Value `1` claims an active run, values below `1000000` mean another run owns the lease, and value `1000000` marks completion. Active duplicates receive HTTP `503`; completed replays return HTTP `202` and refresh the seven-day marker. Downstream errors return HTTP `503` while preserving the claim, avoiding ownership-unsafe deletion. GitHub does not retry failed deliveries by itself: redeliver from the webhook settings once the claim has expired, 10 minutes after the last attempt.

For production, add a separate error workflow using n8n's **Error Trigger** to alert maintainers, and consider replacing environment-variable authentication with n8n credentials managed by the instance.
