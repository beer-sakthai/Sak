from __future__ import annotations

import pytest

from sakthai.memory.store import SNAPSHOT_VERSION, MemoryStore


@pytest.fixture
def secret() -> str:
    return "sk-ant-api03-1234567890123456789012345678901234567890"


def test_add_fact_redacts_all_fields(store: MemoryStore, secret: str) -> None:
    store.add_fact(
        value=f"secret value {secret}",
        kind=f"kind-{secret}",
        key=f"key-{secret}",
        source_session=f"session-{secret}",
        tags=[secret, "safe"],
    )
    fact = store.list_facts()[0]
    assert secret not in fact.value
    assert "[REDACTED]" in fact.value
    assert secret not in fact.kind
    assert "[REDACTED]" in fact.kind
    assert secret not in fact.key
    assert "[REDACTED]" in fact.key
    assert secret not in fact.tags
    assert "[REDACTED]" in fact.tags
    assert "safe" in fact.tags
    assert secret not in fact.source_session
    assert "[REDACTED]" in fact.source_session


def test_update_fact_redacts_all_fields(store: MemoryStore, secret: str) -> None:
    fid = store.add_fact("safe")
    store.update_fact(fid, value=f"new secret {secret}", tags=[secret])
    fact = store.list_facts()[0]
    assert secret not in fact.value
    assert "[REDACTED]" in fact.value
    assert secret not in fact.tags
    assert "[REDACTED]" in fact.tags


def test_add_observation_redacts_all_fields(store: MemoryStore, secret: str) -> None:
    store.add_observation(summary=f"obs secret {secret}", evidence_session_id=f"session-{secret}")
    obs = store.top_observations()[0]
    assert secret not in obs.summary
    assert "[REDACTED]" in obs.summary
    assert secret not in obs.evidence_session_id
    assert "[REDACTED]" in obs.evidence_session_id


def test_import_from_dict_redacts_all_fields(store: MemoryStore, secret: str) -> None:
    snapshot = {
        "version": SNAPSHOT_VERSION,
        "exported_at": 123,
        "facts": [
            {
                "id": 1,
                "kind": f"kind-{secret}",
                "key": f"key-{secret}",
                "value": f"val-{secret}",
                "source_session": f"sid-{secret}",
                "created_at": 123,
                "updated_at": 123,
                "tags": [secret],
            }
        ],
        "observations": [
            {
                "id": 1,
                "summary": f"sum-{secret}",
                "evidence_session_id": f"sid-{secret}",
                "weight": 1.0,
                "confidence": 0.5,
                "created_at": 123,
            }
        ],
    }
    store.import_from_dict(snapshot, mode="replace")

    fact = store.list_facts()[0]
    assert secret not in fact.kind
    assert secret not in fact.key
    assert secret not in fact.value
    assert secret not in fact.tags
    assert secret not in fact.source_session
    assert "[REDACTED]" in fact.kind
    assert "[REDACTED]" in fact.key
    assert "[REDACTED]" in fact.value
    assert "[REDACTED]" in fact.tags
    assert "[REDACTED]" in fact.source_session

    obs = store.top_observations()[0]
    assert secret not in obs.summary
    assert secret not in obs.evidence_session_id
    assert "[REDACTED]" in obs.summary
    assert "[REDACTED]" in obs.evidence_session_id


def test_additional_secrets_redacted() -> None:
    from sakthai.config import redact_secrets

    # 1. Test AWS key
    aws_key = "AKIA" + "IOSFODNN7EXAMPLE"
    assert redact_secrets(aws_key) == "[REDACTED]"
    assert redact_secrets(f"my key is {aws_key}") == "my key is [REDACTED]"

    # 2. Test fine-grained GitHub PAT
    gh_pat = "github_pat_" + "123456789012345678901234567890123456789012345678901234567890"
    assert redact_secrets(gh_pat) == "[REDACTED]"
    assert redact_secrets(f"my token is {gh_pat}") == "my token is [REDACTED]"

    # 3. Test PEM Private Key block
    pem_block = (
        "-----BEGIN " + "RSA PRIVATE KEY-----\n"
        "MIIEvgIBADANBgkqhkiG9w0BAQEFAASCBKgwggSkAgEAAoIBAQDOf7Zp5iVzZpWk\n"
        "-----END " + "RSA PRIVATE KEY-----"
    )
    assert redact_secrets(pem_block) == "[REDACTED PRIVATE KEY]"
    assert (
        redact_secrets(f"headers\n{pem_block}\nfooters")
        == "headers\n[REDACTED PRIVATE KEY]\nfooters"
    )


# One sample per alternative in ``config.SECRET_PATTERN``, so dropping any
# single prefix from the regex fails exactly one case. Built by concatenation
# to keep gitleaks from flagging literal token shapes in this file.
_PATTERN_SAMPLES = {
    "sk": "sk" + "-" + "a1" * 12,
    "rk": "rk" + "_" + "b2" * 12,
    "pk": "pk" + "_" + "c3" * 12,
    "ck": "ck" + "_" + "d4" * 12,
    "ghp": "ghp" + "_" + "e5" * 18,
    "hf": "hf" + "_" + "f6" * 17,
    "github_pat": "github_pat" + "_" + "g7" * 20,
    "AIza": "AI" + "za" + "h8" * 18,
    "telegram-bot": "1234567890" + ":" + "i9" * 18,
    "AKIA": "AK" + "IA" + "J0" * 8,
    "ASIA (STS)": "AS" + "IA" + "K1" * 8,
    "sdk": "sdk-" + "a1b2c3d4-" + "e5f6-7890-abcd-ef1234567890",
}


@pytest.mark.parametrize("kind", sorted(_PATTERN_SAMPLES))
def test_every_secret_pattern_alternative_is_redacted(kind: str) -> None:
    from sakthai.config import redact_secrets

    sample = _PATTERN_SAMPLES[kind]
    out = redact_secrets(f"token: {sample} end")
    assert sample not in out, kind
    assert out == "token: [REDACTED] end"


def test_redact_new_secret_patterns(store: MemoryStore) -> None:
    # AWS Access Key ID (constructed dynamically to avoid gitleaks false positives)
    aws_prefix = "AKIA"
    aws_suffix = "1234567890123456"
    aws_key = f"{aws_prefix}{aws_suffix}"

    store.add_fact(value=f"my aws key is {aws_key}")
    fact1 = store.list_facts()[0]
    assert aws_key not in fact1.value
    assert "[REDACTED]" in fact1.value

    # Fine-grained GitHub PAT (constructed dynamically to avoid gitleaks false positives)
    gh_prefix = "github_pat_"
    gh_suffix = "a" * 82
    github_pat = f"{gh_prefix}{gh_suffix}"

    store.add_fact(value=f"my pat is {github_pat}")
    fact2 = store.list_facts()[0]
    assert github_pat not in fact2.value
    assert "[REDACTED]" in fact2.value


def test_redact_pem_private_keys(store: MemoryStore) -> None:
    # PEM Private Key (constructed dynamically to avoid gitleaks false positives)
    begin_marker = "-----BEGIN " + "RSA PRIVATE KEY-----"
    end_marker = "-----END " + "RSA PRIVATE KEY-----"
    content = "MIIEowIBAAKCAQE" + "A0Yp7gYm"
    private_key_block = f"{begin_marker}\n{content}\n{end_marker}"

    store.add_fact(value=f"here is a key:\n{private_key_block}\nand some other text")
    fact = store.list_facts()[0]
    assert private_key_block not in fact.value
    assert "[REDACTED PRIVATE KEY]" in fact.value


def test_redact_stripe_and_twilio_secrets() -> None:
    import os
    from unittest.mock import patch

    from sakthai.config import redact_secrets

    # Stripe consumer key (ck_ prefix)
    stripe_ck = "ck_" + "123456789012345678901234567890"
    assert redact_secrets(stripe_ck) == "[REDACTED]"
    assert redact_secrets(f"stripe key: {stripe_ck}") == "stripe key: [REDACTED]"

    # Tracked env secrets
    with patch.dict(
        os.environ,
        {
            "STRIPE_SECRET_KEY": "stripe_secret_" + "val_123",
            "TWILIO_AUTH_TOKEN": "twilio_token_" + "val_123",
        },
    ):
        assert redact_secrets("stripe_secret_val_123") == "[REDACTED]"
        assert redact_secrets("twilio_token_val_123") == "[REDACTED]"


def test_redact_microsoft_graph_secrets() -> None:
    import os
    from unittest.mock import patch

    from sakthai.config import redact_secrets

    with patch.dict(
        os.environ,
        {
            "MS_GRAPH_CLIENT_SECRET": "msgraph_client_secret_xyz123",
            "MS_GRAPH_REFRESH_TOKEN": "msgraph_refresh_token_abc789",
            "MSGRAPH_CLIENT_SECRET": "mcp_msgraph_client_secret_def456",
        },
    ):
        assert redact_secrets("msgraph_client_secret_xyz123") == "[REDACTED]"
        assert redact_secrets("msgraph_refresh_token_abc789") == "[REDACTED]"
        assert redact_secrets("mcp_msgraph_client_secret_def456") == "[REDACTED]"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://user:pw-9x@host.example/r.git", "https://[REDACTED]@host.example/r.git"),
        (
            "fatal: unable to access 'https://bob:hunter2pw@host.example/x/': 403",
            "fatal: unable to access 'https://[REDACTED]@host.example/x/': 403",
        ),
        ("ssh://git:secretpw@host.example:22/r.git", "ssh://[REDACTED]@host.example:22/r.git"),
        # A token-shaped password is caught by the pattern step first; the
        # leftover `user:[REDACTED]@` userinfo must still collapse.
        (
            "https://bob:ghp_" + "a" * 36 + "@host.example/r.git",
            "https://[REDACTED]@host.example/r.git",
        ),
        # A token used as the whole userinfo has no colon and no known prefix: a legacy
        # 40-hex GitHub token, an Azure DevOps PAT (52 base32 characters).
        ("https://" + "0f" * 20 + "@github.com/o/r.git", "https://[REDACTED]@github.com/o/r.git"),
        (
            "git clone https://" + "a2b3" * 13 + "@dev.azure.com/org/p/_git/r failed",
            "git clone https://[REDACTED]@dev.azure.com/org/p/_git/r failed",
        ),
        ("https://" + "Ab_-" * 5 + "@h.example/", "https://[REDACTED]@h.example/"),
    ],
)
def test_redact_url_credentials(raw: str, expected: str) -> None:
    from sakthai.config import redact_secrets

    assert redact_secrets(raw) == expected


@pytest.mark.parametrize(
    "text",
    [
        "git@github.com:org/repo.git",
        "ssh://git@host.example/repo.git",
        "https://host.example/a:b@c",
        "https://host.example:8443/path",
        "see https://example.com/docs for details",
        "user:pw@host with no scheme",
        # A colon-less userinfo is a user name unless it is token-sized (20+ token
        # characters): short names, dotted names and long paths stay readable.
        "ssh://hg@bitbucket.example/r",
        "http://localhost@evil.example/",
        "ssh://687fb7...d998@ssh.hf.jobs",
        "https://www.example.com.verification.example@evil.example/",
        "https://host.example/" + "x" * 30 + "@y",
        "https://host.example?next=" + "x" * 30 + "@y",
        "https://" + "x" * 19 + "@host.example/",
    ],
)
def test_redact_leaves_urls_without_credentials_alone(text: str) -> None:
    from sakthai.config import redact_secrets

    assert redact_secrets(text) == text


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "https://h.example/hook?token=abc123&x=1",
            "https://h.example/hook?token=[REDACTED]&x=1",
        ),
        (
            "https://h.example/p?a=1&api_key=zzz#frag",
            "https://h.example/p?a=1&api_key=[REDACTED]#frag",
        ),
        ("https://h.example/p?Access_Token=zzz", "https://h.example/p?Access_Token=[REDACTED]"),
        # Names that end in a secret word: OAuth, OIDC and signed-URL parameters.
        (
            "https://h.example/cb?client_secret=s3cr3t&refresh_token=rt-1&id_token=eyJ.x.y&state=ok",
            "https://h.example/cb?client_secret=[REDACTED]&refresh_token=[REDACTED]"
            "&id_token=[REDACTED]&state=ok",
        ),
        (
            "https://b.example/o?X-Amz-Signature=abc&X-Amz-Security-Token=def&X-Amz-Date=1",
            "https://b.example/o?X-Amz-Signature=[REDACTED]&X-Amz-Security-Token=[REDACTED]"
            "&X-Amz-Date=1",
        ),
        ("https://h.example/p?private-token=zzz", "https://h.example/p?private-token=[REDACTED]"),
        ("https://h.example/p?page=2&sort=asc", "https://h.example/p?page=2&sort=asc"),
        ("https://h.example/p?monkey=1", "https://h.example/p?monkey=1"),
        # A secret word inside a longer name, or ahead of another word, is not a secret value.
        ("https://h.example/p?keyword=a&secretary=b", "https://h.example/p?keyword=a&secretary=b"),
        ("https://h.example/p?token_type=bearer", "https://h.example/p?token_type=bearer"),
    ],
)
def test_redact_url_query_secrets(raw: str, expected: str) -> None:
    from sakthai.config import redact_secrets

    assert redact_secrets(raw) == expected


@pytest.mark.parametrize(
    "env_var",
    [
        "SAKTHAI_GATEWAY_TOKEN",
        "SAKTHAI_GATEWAY_BEARER_TOKEN",
        "SAKTHAI_API_TOKEN",
        "SAKTHAI_RUNNER_SECRET",
        "SAKTHAI_RUNNER_TOKEN",
        "SAKTHAI_HF_WEBHOOK_SECRET",
        "SAKTHAI_DASHBOARD_TOKEN",
        "A2A_BUS_TOKEN",
        "A2A_BUS_TOKEN_SAKTHAI",
        "FIGMA_ACCESS_TOKEN",
        "FIGMA_TOKEN",
        "LAUNCHDARKLY_SDK_KEY",
        "LD_SDK_KEY",
        "EDGE_CONFIG",
    ],
)
def test_redact_runtime_and_figma_env_tokens(monkeypatch: pytest.MonkeyPatch, env_var: str) -> None:
    """SEC-15 / SEC-36: prefix-less runtime, Figma, LaunchDarkly, and Edge Config tokens must be redacted."""
    from sakthai.config import redact_secrets

    token = f"rand_9f8e7d6c5b4a3210_{env_var.lower()}"
    monkeypatch.setenv(env_var, token)
    assert redact_secrets(f"tok={token}") == "tok=[REDACTED]"


def test_sec36_redact_launchdarkly_sdk_key_pattern() -> None:
    """SEC-36: LaunchDarkly sdk-<uuid> keys are redacted by SECRET_PATTERN even without env var."""
    from sakthai.config import redact_secrets

    sdk_key = "sdk-" + "a1b2c3d4-" + "e5f6-7890-abcd-ef1234567890"
    assert redact_secrets(f"ld={sdk_key}") == "ld=[REDACTED]"


def test_sec34_forget_fact_protects_private_facts(store: MemoryStore) -> None:
    """SEC-34: forget_fact must refuse to delete private (web_auth / no-export) facts unless include_private=True."""
    from sakthai.memory.store import PRIVATE_FACT_KIND, PRIVATE_FACT_TAG

    auth_id = store.add_fact(
        value="bearer-token-secret-value",
        kind=PRIVATE_FACT_KIND,
        key="bearer_token",
        tags=["system", PRIVATE_FACT_TAG],
    )
    tagged_id = store.add_fact(
        value="local-only-secret",
        kind="note",
        tags=[PRIVATE_FACT_TAG],
    )
    normal_id = store.add_fact(value="ordinary note", kind="note")

    # Default forget_fact refuses private rows (by kind or tag), but deletes ordinary rows.
    assert store.forget_fact(auth_id) is False
    assert store.forget_fact(tagged_id) is False
    assert store.get_fact_by_key(PRIVATE_FACT_KIND, "bearer_token") is not None
    assert store.get_fact(tagged_id) is not None

    assert store.forget_fact(normal_id) is True
    assert store.get_fact(normal_id) is None

    # Explicit include_private=True allows deleting private rows.
    assert store.forget_fact(auth_id, include_private=True) is True
    assert store.get_fact_by_key(PRIVATE_FACT_KIND, "bearer_token") is None
    assert store.forget_fact(tagged_id, include_private=True) is True
    assert store.get_fact(tagged_id) is None
